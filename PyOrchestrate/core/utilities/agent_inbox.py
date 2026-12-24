"""How agents talk to the orchestrator: a pipe for each process, one reader."""

from collections import deque
from dataclasses import dataclass, field
from multiprocessing import Pipe
from multiprocessing.connection import Connection, wait
import os
import pickle
from queue import SimpleQueue
import struct
from threading import Event, Lock, Thread

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.utilities.messaging import ServiceMessage

_HEADER = struct.Struct("!Q")
"""Before each message, its length."""
_READ_SIZE = 65536


class AgentPipe:
    """The end of its own pipe that a process agent writes to.

    No other agent writes to it, so there is no lock between processes that an
    agent could keep by dying. ``send`` never waits for the orchestrator: a
    thread, started by the first message, does the writing.

    It is made by ``AgentInbox.open`` and travels with the agent.
    """

    def __init__(self, connection: Connection) -> None:
        self._connection = connection
        self._lock = Lock()
        self._unwritten: SimpleQueue[bytes | None] = SimpleQueue()
        self._writer: Thread | None = None
        self._closed = False

    def __reduce__(self):
        return AgentPipe, (self._connection,)

    @property
    def closed(self) -> bool:
        """Whether nothing else can be sent."""
        return self._closed

    def send(self, target: str, msg: ServiceMessage) -> None:
        """Send a message to the orchestrator, from any thread of the agent.

        Args:
            target: Ignored: a pipe has one reader.
            msg: The message. Its payload has to be picklable.

        Raises:
            ValueError: If the pipe is closed.
        """
        data = pickle.dumps(msg)
        with self._lock:
            if self._closed:
                raise ValueError("The pipe of this agent is closed")
            if self._writer is None:
                writer = Thread(target=self._write, name="AgentPipe", daemon=True)
                writer.start()
                self._writer = writer
            self._unwritten.put(_HEADER.pack(len(data)) + data)

    def close(self) -> None:
        """Refuse other messages and wait until the ones sent are written."""
        with self._lock:
            self._closed = True
            writer = self._writer
        if writer is not None:
            self._unwritten.put(None)
            writer.join()

    def _write(self) -> None:
        while (frame := self._unwritten.get()) is not None:
            left = memoryview(frame)
            try:
                while left:
                    left = left[os.write(self._connection.fileno(), left) :]
            except OSError:
                self._closed = True  # The orchestrator is gone.
                return


@dataclass(eq=False)
class _Incoming:
    """The end of the pipe of an agent that the orchestrator reads."""

    reader: Connection
    writer: Connection
    """Kept open, so the pipe of a dead agent is empty and not at its end."""
    received: bytearray = field(default_factory=bytearray)
    finished: Event | None = None

    def read(self) -> list[bytes]:
        """Take what has arrived, without waiting for the rest of a message."""
        self.received += os.read(self.reader.fileno(), _READ_SIZE)
        messages = []
        while len(self.received) >= _HEADER.size:
            end = _HEADER.size + _HEADER.unpack_from(self.received)[0]
            if len(self.received) < end:
                break
            messages.append(bytes(self.received[_HEADER.size : end]))
            del self.received[:end]
        return messages

    def close(self) -> None:
        self.reader.close()
        self.writer.close()


class AgentInbox:
    """What the agents tell the orchestrator.

    Each process agent writes to a pipe of its own, made by ``open``. The agents
    that run in the process of the orchestrator use ``send``. One thread reads
    everything with ``receive``. It never waits for the rest of a message, so an
    agent that dies while it writes loses that message and stops nobody.

    The messages of an agent arrive in the order it sent them.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._pipes: dict[AttemptKey, _Incoming] = {}
        self._local: list[bytes | Event] = []
        # Used only by the thread that receives.
        self._batch: deque[bytes | Event] = deque()
        self._wake_reader, self._wake_writer = Pipe(duplex=False)
        os.set_blocking(self._wake_writer.fileno(), False)
        self._closed = False

    @property
    def closed(self) -> bool:
        """Whether nothing else can be sent or received."""
        return self._closed

    def open(self, key: AttemptKey) -> AgentPipe:
        """Make the pipe of an agent that runs in a process of its own.

        Args:
            key: The attempt that writes to it.

        Raises:
            ValueError: If the inbox is closed.
        """
        with self._lock:
            self._refuse_if_closed()
            pipe = self._pipes[key] = _Incoming(*Pipe(duplex=False))
            self._wake()
            return AgentPipe(pipe.writer)

    def send(self, target: str, msg: ServiceMessage) -> None:
        """Send a message from this process, from any thread.

        Args:
            target: Ignored: an inbox has one reader.
            msg: The message. It is copied, so its payload has to be picklable.

        Raises:
            ValueError: If the inbox is closed.
        """
        data = pickle.dumps(msg)
        with self._lock:
            self._refuse_if_closed()
            self._local.append(data)
            self._wake()

    def receive(self, timeout: float | None) -> ServiceMessage | None:
        """Return the next message, or None if there is none.

        Call it from one thread only, once done with the message before.

        Args:
            timeout: Seconds to wait at most; None sets no limit. The wait also
                ends, without a message, when an agent starts or ends.

        Raises:
            ValueError: If the inbox is closed.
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

        What is left of a message cut short is dropped, with the pipe.

        Args:
            key: The attempt that has ended.
            timeout: Seconds to wait at most, if nobody is receiving.
        """
        finished = Event()
        with self._lock:
            if self._closed:
                return
            pipe = self._pipes.get(key)
            if pipe is None:
                self._local.append(finished)
            else:
                pipe.finished = finished
            self._wake()
        finished.wait(timeout)

    def close(self) -> None:
        """Release the pipes. What was not received yet is lost."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for pipe in self._pipes.values():
                pipe.close()
            self._pipes.clear()
            self._wake_reader.close()
            self._wake_writer.close()

    def _collect(self, timeout: float | None) -> list[bytes | Event]:
        """Take a little from everyone, so that nobody holds up the others."""
        with self._lock:
            self._refuse_if_closed()
            pipes = dict(self._pipes)
        # Noted before looking for data: later there may still be some to read.
        ending = {key: pipe.finished for key, pipe in pipes.items() if pipe.finished}
        readers = [pipe.reader for pipe in pipes.values()]
        ready = set(wait([self._wake_reader, *readers], 0 if ending else timeout))
        if self._wake_reader in ready:
            os.read(self._wake_reader.fileno(), _READ_SIZE)
        with self._lock:
            local, self._local = self._local, []
        items: list[bytes | Event] = []
        for key, pipe in pipes.items():
            if pipe.reader in ready:
                items.extend(pipe.read())
            elif key in ending:
                self._forget(key)
                items.append(ending[key])
        return items + local

    def _forget(self, key: AttemptKey) -> None:
        with self._lock:
            pipe = self._pipes.pop(key, None)
            if pipe is not None:
                pipe.close()

    def _wake(self) -> None:
        """Interrupt the wait of the reader. The caller holds the lock."""
        try:
            os.write(self._wake_writer.fileno(), b"\0")
        except BlockingIOError:
            pass  # It has plenty of reasons to wake up already.

    def _refuse_if_closed(self) -> None:
        if self._closed:
            raise ValueError("The inbox of the orchestrator is closed")
