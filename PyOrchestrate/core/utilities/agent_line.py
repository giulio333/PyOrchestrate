"""The line between the orchestrator and each agent, which carries both ways."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from contextlib import suppress
import errno
import os
import pickle
from queue import SimpleQueue
import selectors
import socket
import struct
from threading import Event, Lock, Thread
import time
import traceback
import weakref

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.messages import (
    AgentMessage,
    CapabilityCall,
    OrchestratorMessage,
    ServiceReply,
)
from PyOrchestrate.core.utilities.waker import Waker

_HEADER = struct.Struct("!Q")
"""Before each message, its length."""
_TURN_SIZE = 65536
"""How much of a line is read or written before looking at the others."""
_TURN_MESSAGES = 64
"""The same, in messages, for an agent that runs in a thread."""
_NO_MEMORY_WAIT = 0.01
"""Seconds before writing again, after the system had no memory for it (ENOBUFS)."""
_FAILED_WAIT = 0.1
"""Seconds before waiting for the agents again, after the system failed to."""
_SELECT_LIMIT = 512
"""How many sockets Windows can wait on at once."""


def _frame(msg: AgentMessage | OrchestratorMessage) -> bytes:
    data = pickle.dumps(msg)
    return _HEADER.pack(len(data)) + data


class _Frames:
    """Puts together the messages of a line, which is read in pieces."""

    def __init__(self) -> None:
        self._received = bytearray()

    def add(self, data: bytes) -> list[bytes]:
        """Take the next piece and return the messages it completes."""
        received = self._received
        received += data
        messages = []
        start = 0
        while len(received) - start >= _HEADER.size:
            first = start + _HEADER.size
            end = first + _HEADER.unpack_from(received, start)[0]
            if len(received) < end:
                break
            messages.append(bytes(memoryview(received)[first:end]))
            start = end
        del received[:start]
        return messages


def _open_pair() -> tuple[socket.socket, socket.socket]:
    """Make the two ends of a line; the first one never blocks."""
    ours, theirs = socket.socketpair()
    if ours.family in (socket.AF_INET, socket.AF_INET6):
        # Windows makes them of TCP, which would hold a short message back.
        for end in (ours, theirs):
            end.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    ours.setblocking(False)
    return ours, theirs


_our_ends: "weakref.WeakSet[socket.socket]" = weakref.WeakSet()
"""The orchestrator's ends of the lines made in this process."""
_our_ends_lock = Lock()
"""Held while one is made, so that no fork falls in the middle.

A thread that forks holds it for as long as the other modules make it wait, and they
may wait for any thread: loguru waits for every sink. So nobody asks for it while
holding another lock, nor in a thread that others wait for.
"""


def _close_inherited_ends() -> None:
    """Close, in a process just forked, its copies of the orchestrator's ends.

    A line closes for its agent when nobody holds the other end. The agents would
    hold it for each other, and for themselves, after the orchestrator has closed it
    or has died.
    """
    try:
        for end in list(_our_ends):
            with suppress(OSError):
                end.close()
    finally:
        _our_ends_lock.release()


if hasattr(os, "register_at_fork"):  # Not on Windows, which has no fork.
    os.register_at_fork(
        before=_our_ends_lock.acquire,
        after_in_parent=_our_ends_lock.release,
        after_in_child=_close_inherited_ends,
    )


class AgentLink:
    """The end of its line that an agent holds.

    ``AgentHub.open`` makes the ones that reach an orchestrator. This one, for an
    agent started without, leads nowhere: what is sent is dropped and nothing
    arrives.
    """

    connected = False
    """Whether an orchestrator is at the other end."""

    def __init__(self) -> None:
        self._closed = False
        self._calls: SimpleQueue[CapabilityCall | None] = SimpleQueue()
        self._on_reply: Callable[[ServiceReply | None], None] | None = None

    def __reduce__(self):
        return AgentLink, ()

    @property
    def closed(self) -> bool:
        """Whether nothing else can be sent."""
        return self._closed

    def send(self, msg: AgentMessage) -> None:
        """Send a message to the orchestrator, from any thread, without waiting.

        Args:
            msg: The message. It is copied, so it has to be picklable.

        Raises:
            ValueError: If the link is closed.
        """

    def calls(self) -> SimpleQueue[CapabilityCall | None]:
        """Return where the capability calls for this agent arrive.

        None is there once the line has closed: no others will come.
        """
        return self._calls

    def on_reply(self, handler: Callable[[ServiceReply | None], None]) -> None:
        """Choose who gets the answers to the Service calls of this agent.

        Args:
            handler: Called for each one, from a thread that must not be made to
                wait, and with None once the line has closed.
        """
        self._on_reply = handler

    def close(self) -> None:
        """Refuse other messages and wait until the ones sent are written."""
        self._closed = True
        self._on_reply = None

    def deliver(self, msg: OrchestratorMessage) -> None:
        """Hand a message of the orchestrator to who waits for it."""
        if isinstance(msg, CapabilityCall):
            self._calls.put(msg)
        elif (handler := self._on_reply) is not None:
            handler(msg)

    def hang_up(self) -> None:
        """Tell who waits for a message that the line has closed."""
        self._closed = True
        self._calls.put(None)
        if (handler := self._on_reply) is not None:
            handler(None)


class ThreadLink(AgentLink):
    """The link of an agent that runs in the process of the orchestrator."""

    connected = True

    def __init__(self, hub: AgentHub, key: AttemptKey) -> None:
        super().__init__()
        self.key = key
        self._hub = hub

    def __reduce__(self):
        raise TypeError("The link of a thread agent cannot leave its process")

    @property
    def closed(self) -> bool:
        """Whether nothing else can be sent."""
        return self._closed or self._hub.closed

    def send(self, msg: AgentMessage) -> None:
        if self._closed:
            raise ValueError("The link of this agent is closed")
        self._hub._take(self, pickle.dumps(msg))


class ProcessLink(AgentLink):
    """The link of an agent that runs in a process of its own.

    No other agent writes to its line, so there is no lock between processes that
    an agent could keep by dying. ``send`` never waits for the orchestrator: a
    thread, started by the first message, does the writing. Another one reads what
    arrives, from when somebody first asks for it.
    """

    connected = True

    def __init__(self, line: socket.socket) -> None:
        super().__init__()
        line.setblocking(True)  # Whatever socket.setdefaulttimeout() was told.
        self._line = line
        self._lock = Lock()
        self._unwritten: SimpleQueue[bytes | None] = SimpleQueue()
        self._writer: Thread | None = None
        self._reader: Thread | None = None

    def __reduce__(self):
        return ProcessLink, (self._line,)

    def send(self, msg: AgentMessage) -> None:
        frame = _frame(msg)
        with self._lock:
            if self._closed:
                raise ValueError("The link of this agent is closed")
            if self._writer is None:
                writer = Thread(target=self._write, name="AgentWriter", daemon=True)
                writer.start()
                self._writer = writer
            self._unwritten.put(frame)

    def calls(self) -> SimpleQueue[CapabilityCall | None]:
        self._start_reading()
        return super().calls()

    def on_reply(self, handler: Callable[[ServiceReply | None], None]) -> None:
        super().on_reply(handler)
        self._start_reading()

    def close(self) -> None:
        """Refuse other messages and wait until the ones sent are written.

        The wait also ends when the orchestrator closes the line, or dies.
        """
        with self._lock:
            super().close()
            writer = self._writer
            self._unwritten.put(None)
        if writer is not None:
            writer.join()
        if os.name != "posix":
            # A process that ends on Windows resets the sockets it has left open, and
            # what the orchestrator has not read yet is lost with the connection.
            with suppress(OSError):
                self._line.shutdown(socket.SHUT_WR)

    def _write(self) -> None:
        while (frame := self._unwritten.get()) is not None:
            try:
                self._send_all(frame)
            except OSError:
                self._closed = True  # The orchestrator is gone.
                return

    def _send_all(self, frame: bytes) -> None:
        unsent = memoryview(frame)
        while unsent:
            try:
                unsent = unsent[self._line.send(unsent) :]
            except OSError as error:
                if error.errno != errno.ENOBUFS:
                    raise
                time.sleep(_NO_MEMORY_WAIT)

    def _start_reading(self) -> None:
        with self._lock:
            if self._reader is None:
                reader = Thread(target=self._read, name="AgentReader", daemon=True)
                reader.start()
                self._reader = reader

    def _read(self) -> None:
        frames = _Frames()
        try:
            while data := self._line.recv(_TURN_SIZE):
                for message in frames.add(data):
                    try:
                        self.deliver(pickle.loads(message))
                    except Exception:
                        traceback.print_exc()  # The next ones can still be read.
        except OSError:
            pass
        self.hang_up()  # The orchestrator is gone.


class _Line:
    """The end of the line of a process agent that the orchestrator holds."""

    def __init__(self, key: AttemptKey) -> None:
        self.key = key
        # `theirs` stays open here too, so the line of a dead agent is empty and
        # not at its end.
        with _our_ends_lock:
            self.ours, self.theirs = _open_pair()
            _our_ends.add(self.ours)
        self._lock = Lock()
        self._unwritten: deque[memoryview] = deque()
        self._frames = _Frames()
        self._closed = False

    def events(self) -> int:
        """Tell what to wait for; 0 if the line is closed."""
        with self._lock:
            if self._closed:
                return 0
            writing = selectors.EVENT_WRITE if self._unwritten else 0
            return selectors.EVENT_READ | writing

    def write(self, frame: bytes) -> bool:
        """Write what there is room for, behind what is still unwritten.

        An error of the system is left to ``flush``, which will meet it again if it
        lasts.

        Returns:
            Whether from now on something is left for ``flush``.

        Raises:
            ValueError: If the line is closed.
        """
        with self._lock:
            if self._closed:
                raise ValueError("The line of this agent is closed")
            in_line = bool(self._unwritten)
            self._unwritten.append(memoryview(frame))
            if in_line:
                return False
            with suppress(OSError):
                self._write_some()
            return bool(self._unwritten)

    def flush(self) -> bool:
        """Write a little of what is left, now that there is room.

        Returns:
            Whether to wait before the next try, because the system has no memory for
            it: the line counts as having room all the same.

        Raises:
            OSError: If the line is broken.
        """
        with self._lock:
            try:
                self._write_some()
            except OSError as error:
                if error.errno != errno.ENOBUFS:
                    raise
                return True
            return False

    def _write_some(self) -> None:
        room = _TURN_SIZE
        try:
            while self._unwritten and room > 0:
                frame = self._unwritten[0]
                sent = self.ours.send(frame[:room])
                room -= sent
                if sent < len(frame):
                    self._unwritten[0] = frame[sent:]
                else:
                    self._unwritten.popleft()
        except BlockingIOError:
            pass

    def read(self) -> list[bytes]:
        """Take what has arrived, without waiting for the rest of a message."""
        try:
            data = self.ours.recv(_TURN_SIZE)
        except BlockingIOError:
            return []
        if not data:
            raise EOFError("The line of an agent has closed")
        return self._frames.add(data)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._unwritten.clear()
            # Not with shutdown(): what it does to an agent that is writing depends
            # on the system. An agent sees the last copy of `ours` close on all.
            if os.name == "posix":
                # A process forked in the middle of close() has a copy that it cannot
                # find. This leaves it one of `theirs`, which does no harm.
                with suppress(OSError):
                    os.dup2(self.theirs.fileno(), self.ours.fileno(), False)
            self.ours.close()
            self.theirs.close()


class AgentHub:
    """The lines of the agents, on the side of the orchestrator.

    ``open`` makes the line of each attempt. One thread receives what all the agents
    say, with ``receive``; any thread speaks to one of them with ``tell``. Neither
    waits for an agent: the rest of a message that is still arriving, or that has no
    room to leave, is for a next turn. So an agent that dies while it writes loses
    that message and stops nobody, and one that does not read holds up only itself.

    On a line the messages arrive in the order they were sent, each way.
    """

    def __init__(self) -> None:
        # Guards the fields down to `_closed`. The lock of a line is never taken
        # while holding it, nor the other way round.
        self._lock = Lock()
        self._lines: dict[AttemptKey, _Line] = {}
        self._threads: dict[AttemptKey, ThreadLink] = {}
        self._local: dict[ThreadLink, deque[bytes]] = {}
        """What each thread agent has said, until its turn."""
        self._changed: list[_Line] = []
        """Lines to wait on for something else than before."""
        self._ending: dict[_Line | ThreadLink, Event] = {}
        """Who has ended, until a turn finds nothing more of theirs."""
        self._closed = False
        # Held during a turn of the thread that receives, so that nothing it is
        # waiting on is closed meanwhile.
        self._turn = Lock()
        self._selector = selectors.DefaultSelector()
        self._waker = Waker()
        self._selector.register(self._waker.reader, selectors.EVENT_READ)
        # Used only by the thread that receives.
        self._batch: deque[tuple[AttemptKey, bytes] | Event] = deque()
        self._no_memory: list[_Line] = []
        """Lines to write on again after a while."""

    @property
    def closed(self) -> bool:
        """Whether nothing else can be sent or received."""
        return self._closed

    def open(self, key: AttemptKey, process: bool = True) -> AgentLink:
        """Make the line of an attempt and return the end for its agent.

        It waits while another thread forks: do not call it with a lock held.

        Args:
            key: The attempt.
            process: Whether the agent runs in a process of its own, and not in a
                thread of this one.

        Raises:
            ValueError: If the hub is closed.
            OSError: If the system allows no other line.
        """
        if not process:
            with self._lock:
                self._refuse_if_closed()
                thread_link = self._threads[key] = ThreadLink(self, key)
                return thread_link
        line = _Line(key)
        # Made now: once the hub has the line, another thread may close it.
        link = ProcessLink(line.theirs)
        try:
            with self._lock:
                self._refuse_if_closed()
                if (
                    isinstance(self._selector, selectors.SelectSelector)
                    and len(self._lines) + 1 >= _SELECT_LIMIT  # One is the waker.
                ):
                    raise OSError(
                        errno.EMFILE, "Too many process agents for this system"
                    )
                self._lines[key] = line
                self._changed.append(line)
        except (OSError, ValueError):
            line.close()
            raise
        self._waker.set()
        return link

    def tell(self, key: AttemptKey, msg: OrchestratorMessage) -> None:
        """Send a message to an agent, from any thread, without waiting for it.

        What does not fit in the line now is written by the thread that receives, as
        soon as the agent makes room.

        Args:
            key: The attempt to speak to.
            msg: The message. It has to be picklable. An agent that runs in a thread
                gets this very object, not a copy.

        Raises:
            ValueError: If the attempt has no line, or no longer.
        """
        with self._lock:
            link, line = self._threads.get(key), self._lines.get(key)
        if link is not None:
            link.deliver(msg)
        elif line is None:
            raise ValueError("The line of this agent is closed")
        elif line.write(_frame(msg)):
            with self._lock:
                self._changed.append(line)
            self._waker.set()

    def receive(self, timeout: float | None) -> tuple[AttemptKey, object] | None:
        """Return the next message of an agent, or None if there is none.

        It comes with the attempt whose line carried it: an agent cannot pass for
        another one. It is whatever the agent sent, even something else than an
        ``AgentMessage``.

        Call it from one thread only, once done with the message before.

        Args:
            timeout: Seconds to wait at most; None sets no limit. The wait may also
                end earlier, without a message.

        Raises:
            ValueError: If the hub is closed.
            RuntimeError: If a message cannot be unpickled, or the system fails to
                wait for one. The next ones can still be received.
        """
        if not self._batch:
            try:
                self._batch.extend(self._collect(timeout))
            except (OSError, ValueError) as error:
                if self._closed:
                    raise
                time.sleep(_FAILED_WAIT)  # It may last: do not spin.
                raise RuntimeError(f"Cannot wait for the agents: {error}") from error
        while self._batch:
            item = self._batch.popleft()
            if isinstance(item, Event):
                item.set()
                continue
            key, data = item
            try:
                return key, pickle.loads(data)
            except Exception as error:
                raise RuntimeError(
                    f"Unreadable message of an agent: {error}"
                ) from error
        return None

    def finish(self, key: AttemptKey, timeout: float = 1.0) -> None:
        """Wait until the last messages of an agent that has ended are handled.

        Then its line is closed. What is left of a message cut short, or that the
        agent has not read, is dropped.

        Args:
            key: The attempt that has ended.
            timeout: Seconds to wait at most, if nobody is receiving.
        """
        finished = Event()
        with self._lock:
            if self._closed:
                return
            ended = self._lines.get(key) or self._threads.get(key)
            if ended is None:
                return
            finished = self._ending.setdefault(ended, finished)
        self._waker.set()
        finished.wait(timeout)

    def close(self) -> None:
        """Close every line. What was not received yet is lost."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._waker.set()
        with self._turn:
            self._selector.close()
            for line in self._lines.values():
                line.close()
            for link in self._threads.values():
                link.hang_up()
            for finished in self._ending.values():
                finished.set()
            for kept in (self._lines, self._threads, self._local, self._ending):
                kept.clear()
            self._waker.close()

    def _take(self, link: ThreadLink, data: bytes) -> None:
        """Queue a message of a thread agent."""
        with self._lock:
            self._refuse_if_closed()
            self._local.setdefault(link, deque()).append(data)
        self._waker.set()

    def _collect(self, timeout: float | None) -> list[tuple[AttemptKey, bytes] | Event]:
        """Take a little from everyone, so that nobody holds up the others."""
        items: list[tuple[AttemptKey, bytes] | Event] = []
        with self._turn:
            with self._lock:
                self._refuse_if_closed()
                changed, self._changed = self._changed, []
                # Noted before looking for data: later there may still be some to read.
                ending = dict(self._ending)
                if ending or self._local:
                    timeout = 0
            if self._no_memory and (timeout is None or timeout > _NO_MEMORY_WAIT):
                timeout = _NO_MEMORY_WAIT
            for line in changed:
                self._watch(line)
            found = self._selector.select(timeout)
            waited, self._no_memory = self._no_memory, []
            for line in waited:
                self._watch(line)
            for ready, events in found:
                line = ready.data
                if line is None:
                    self._waker.clear()
                    continue
                try:
                    if events & selectors.EVENT_WRITE:
                        if line.flush():
                            self._no_memory.append(line)
                        self._watch(line)
                    if events & selectors.EVENT_READ:
                        ending.pop(line, None)
                        items += [(line.key, data) for data in line.read()]
                except (EOFError, OSError):
                    # Only this line is broken. Its agent ends when its process does.
                    self._close(line)
            with self._lock:
                for link, said in list(self._local.items()):
                    ending.pop(link, None)
                    for _ in range(min(len(said), _TURN_MESSAGES)):
                        items.append((link.key, said.popleft()))
                    if not said:
                        del self._local[link]
            for ended, finished in ending.items():
                if isinstance(ended, _Line):
                    self._close(ended)
                else:
                    ended.hang_up()
                with self._lock:
                    self._lines.pop(ended.key, None)
                    self._threads.pop(ended.key, None)
                    del self._ending[ended]
                items.append(finished)
        return items

    def _watch(self, line: _Line) -> None:
        """Wait on a line for what it needs now, or close it if that cannot be done."""
        events = line.events()
        if not events:
            return
        if line in self._no_memory:
            events = selectors.EVENT_READ
        try:
            try:
                self._selector.modify(line.ours, events, line)
            except KeyError:
                self._selector.register(line.ours, events, line)
        except (OSError, ValueError):
            self._close(line)

    def _close(self, line: _Line) -> None:
        """Close a line, after having stopped waiting on it.

        The other way round, a copy that a fork has just made would keep it among
        the ones that are ready.
        """
        if line.events():
            with suppress(KeyError):  # It may never have got that far.
                self._selector.unregister(line.ours)
        line.close()

    def _refuse_if_closed(self) -> None:
        if self._closed:
            raise ValueError("The hub of the orchestrator is closed")
