"""The line between the orchestrator and each agent, which carries both ways."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
import multiprocessing
import os
import pickle
from queue import SimpleQueue
import selectors
import socket
import struct
from threading import Event, Lock, Thread
import traceback

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.utilities.messaging import ServiceMessage, _Waker

_HEADER = struct.Struct("!Q")
"""Before each message, its length."""
_TURN_SIZE = 65536
"""How much of a line is read or written before looking at the others."""
_TURN_MESSAGES = 64
"""The same, in messages, for an agent that runs in a thread."""
_ALIVE_CHECK = 0.2
"""Seconds between two looks at the orchestrator, for an agent that waits for it."""


def _frame(msg: ServiceMessage) -> bytes:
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


def _orchestrator_is_gone() -> bool:
    """Tell whether the process that started this one has ended."""
    parent = multiprocessing.parent_process()
    if parent is None:
        return False
    if multiprocessing.get_start_method() == "fork":
        # The other agents hold copies of what would tell the end of the parent.
        return os.getppid() != parent.pid
    return not parent.is_alive()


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
        self._calls: SimpleQueue[ServiceMessage | None] = SimpleQueue()
        self._on_reply: Callable[[ServiceMessage | None], None] | None = None

    def __reduce__(self):
        return AgentLink, ()

    @property
    def closed(self) -> bool:
        """Whether nothing else can be sent."""
        return self._closed

    def send(self, msg: ServiceMessage) -> None:
        """Send a message to the orchestrator, from any thread, without waiting.

        Args:
            msg: The message. It is copied, so its payload has to be picklable.

        Raises:
            ValueError: If the link is closed.
        """

    def calls(self) -> SimpleQueue[ServiceMessage | None]:
        """Return where the capability calls for this agent arrive.

        None is there when the line has closed and no others will come.
        """
        return self._calls

    def on_reply(self, handler: Callable[[ServiceMessage | None], None]) -> None:
        """Choose who gets the answers to the Service calls of this agent.

        Args:
            handler: Called for each one, from a thread that must not be made to
                wait, and with None when the line has closed.
        """
        self._on_reply = handler

    def close(self) -> None:
        """Refuse other messages and wait until the ones sent are written."""
        self._closed = True
        self._on_reply = None

    def deliver(self, msg: ServiceMessage) -> None:
        """Hand a message of the orchestrator to who waits for it."""
        if "capability" in msg.payload:
            self._calls.put(msg)
        elif (handler := self._on_reply) is not None:
            handler(msg)


class ThreadLink(AgentLink):
    """The link of an agent that runs in the process of the orchestrator."""

    connected = True

    def __init__(self, hub: AgentHub) -> None:
        super().__init__()
        self._hub = hub

    def __reduce__(self):
        raise TypeError("The link of a thread agent cannot leave its process")

    @property
    def closed(self) -> bool:
        """Whether nothing else can be sent."""
        return self._closed or self._hub.closed

    def send(self, msg: ServiceMessage) -> None:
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

    def send(self, msg: ServiceMessage) -> None:
        frame = _frame(msg)
        with self._lock:
            if self._closed:
                raise ValueError("The link of this agent is closed")
            if self._writer is None:
                writer = Thread(target=self._write, name="AgentWriter", daemon=True)
                writer.start()
                self._writer = writer
            self._unwritten.put(frame)

    def calls(self) -> SimpleQueue[ServiceMessage | None]:
        self._start_reading()
        return super().calls()

    def on_reply(self, handler: Callable[[ServiceMessage | None], None]) -> None:
        super().on_reply(handler)
        self._start_reading()

    def close(self) -> None:
        """Refuse other messages and wait until the ones sent are written.

        It does not wait for an orchestrator that is gone.
        """
        with self._lock:
            super().close()
            writer = self._writer
            self._unwritten.put(None)
        while writer is not None and writer.is_alive() and not _orchestrator_is_gone():
            writer.join(_ALIVE_CHECK)

    def _write(self) -> None:
        while (frame := self._unwritten.get()) is not None:
            try:
                self._line.sendall(frame)
            except OSError:
                self._closed = True  # The orchestrator is gone.
                return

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
        self._closed = True  # The orchestrator is gone.
        self._calls.put(None)
        if (handler := self._on_reply) is not None:
            handler(None)


class _Line:
    """The end of the line of a process agent that the orchestrator holds."""

    def __init__(self, key: AttemptKey) -> None:
        self.key = key
        # `theirs` stays open here too, so the line of a dead agent is empty and
        # not at its end.
        self.ours, self.theirs = _open_pair()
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
            self._write_some()
            return bool(self._unwritten)

    def flush(self) -> None:
        """Write a little of what is left, now that there is room."""
        with self._lock:
            self._write_some()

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
            try:
                # An agent still there sees it close, whoever else has a copy.
                self.ours.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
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
        self._local: dict[ThreadLink, deque[bytes | Event]] = {}
        """What each thread agent has said, until its turn."""
        self._changed: list[_Line] = []
        """Lines to wait on for something else than before."""
        self._ending: dict[_Line, Event] = {}
        self._closed = False
        # Held during a turn of the thread that receives, so that nothing it is
        # waiting on is closed meanwhile.
        self._turn = Lock()
        self._selector = selectors.DefaultSelector()
        self._waker = _Waker()
        self._selector.register(self._waker.reader, selectors.EVENT_READ)
        # Used only by the thread that receives.
        self._batch: deque[bytes | Event] = deque()

    @property
    def closed(self) -> bool:
        """Whether nothing else can be sent or received."""
        return self._closed

    def open(self, key: AttemptKey, process: bool = True) -> AgentLink:
        """Make the line of an attempt and return the end for its agent.

        Args:
            key: The attempt.
            process: Whether the agent runs in a process of its own, and not in a
                thread of this one.

        Raises:
            ValueError: If the hub is closed.
        """
        with self._lock:
            self._refuse_if_closed()
            if not process:
                link = self._threads[key] = ThreadLink(self)
                return link
            line = self._lines[key] = _Line(key)
            self._changed.append(line)
        self._waker.set()
        return ProcessLink(line.theirs)

    def tell(self, key: AttemptKey, msg: ServiceMessage) -> None:
        """Send a message to an agent, from any thread, without waiting for it.

        What does not fit in the line now is written by the thread that receives, as
        soon as the agent makes room.

        Args:
            key: The attempt to speak to.
            msg: The message. Its payload has to be picklable.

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

    def receive(self, timeout: float | None) -> ServiceMessage | None:
        """Return the next message of an agent, or None if there is none.

        Call it from one thread only, once done with the message before.

        Args:
            timeout: Seconds to wait at most; None sets no limit. The wait may also
                end earlier, without a message.

        Raises:
            ValueError: If the hub is closed.
            RuntimeError: If a message cannot be unpickled. The next ones can
                still be received.
        """
        if not self._batch:
            self._batch.extend(self._collect(timeout))
        while self._batch:
            item = self._batch.popleft()
            if isinstance(item, Event):
                item.set()
                continue
            try:
                return pickle.loads(item)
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
            if (line := self._lines.get(key)) is not None:
                finished = self._ending.setdefault(line, finished)
            elif (link := self._threads.get(key)) is not None:
                self._local.setdefault(link, deque()).append(finished)
            else:
                return
        self._waker.set()
        finished.wait(timeout)
        with self._lock:
            self._threads.pop(key, None)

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
            self._lines.clear()
            self._threads.clear()
            self._waker.close()

    def _take(self, link: ThreadLink, data: bytes) -> None:
        """Queue a message of a thread agent."""
        with self._lock:
            self._refuse_if_closed()
            self._local.setdefault(link, deque()).append(data)
        self._waker.set()

    def _collect(self, timeout: float | None) -> list[bytes | Event]:
        """Take a little from everyone, so that nobody holds up the others."""
        items: list[bytes | Event] = []
        with self._turn:
            with self._lock:
                self._refuse_if_closed()
                changed, self._changed = self._changed, []
                # Noted before looking for data: later there may still be some to read.
                ending = dict(self._ending)
                if ending or self._local:
                    timeout = 0
            for line in changed:
                self._watch(line)
            for ready, events in self._selector.select(timeout):
                line = ready.data
                if line is None:
                    self._waker.clear()
                    continue
                try:
                    if events & selectors.EVENT_WRITE:
                        line.flush()
                        self._watch(line)
                    if events & selectors.EVENT_READ:
                        ending.pop(line, None)
                        items += line.read()
                except (EOFError, OSError):
                    # Only this line is broken. Its agent ends when its process does.
                    self._close(line)
            with self._lock:
                for link, said in list(self._local.items()):
                    for _ in range(min(len(said), _TURN_MESSAGES)):
                        items.append(said.popleft())
                    if not said:
                        del self._local[link]
            for line, finished in ending.items():
                self._close(line)
                with self._lock:
                    del self._lines[line.key], self._ending[line]
                items.append(finished)
        return items

    def _watch(self, line: _Line) -> None:
        """Wait on a line for what it needs now."""
        events = line.events()
        if not events:
            return
        try:
            self._selector.modify(line.ours, events, line)
        except KeyError:
            self._selector.register(line.ours, events, line)

    def _close(self, line: _Line) -> None:
        """Close a line, after having stopped waiting on it.

        The other way round, a copy inherited by another agent would keep it among
        the ones that are ready.
        """
        if line.events():
            self._selector.unregister(line.ours)
        line.close()

    def _refuse_if_closed(self) -> None:
        if self._closed:
            raise ValueError("The hub of the orchestrator is closed")
