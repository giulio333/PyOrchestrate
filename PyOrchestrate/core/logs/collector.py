"""The side of the orchestrator: it receives the lines and keeps them."""

from dataclasses import dataclass, field
import hmac
import secrets
from threading import Event, Lock, Thread
import time

from loguru import logger
import zmq

from PyOrchestrate.core.logs.line import ERROR_NO, WARNING_NO, LogLine, LogSource
from PyOrchestrate.core.logs.store import LogStore
from PyOrchestrate.core.logs.wire import GOODBYE, Ended, Finished, unpack

QUEUE_LIMIT = 1000
"""Lines waiting on each side of the channel; beyond them the agent drops."""
END_GRACE = 1.0
"""Seconds an ended attempt has for its last lines to arrive."""
_POLL_MS = 50


@dataclass(frozen=True)
class LogAddress:
    """What the process of an agent needs to send its lines."""

    endpoint: str
    code: str = field(repr=False)
    """Tells the agents of this orchestrator from any other local program."""
    level_no: int
    """Lines below it are not sent."""


class LogCollector:
    """Receives the lines of the agents and hands them to a store.

    The agents of this process call it; those of the others write to its
    address. Only its own thread reads the channel. It logs nothing itself, since
    it is called from inside the sinks of the agents.
    """

    def __init__(self, store: LogStore, level: str) -> None:
        """
        Args:
            store: Where the lines are kept.
            level: Name of the lowest level to collect, as loguru knows it.
        """
        self.store = store
        self.level = level
        self._lock = Lock()
        self._wrote: set[LogSource] = set()
        self._finished: set[LogSource] = set()
        self._ended: list[tuple[float, Ended]] = []
        """The attempts that are over, with how long to wait for their lines."""
        self._children: dict[str, str] = {}
        """The children of pools that are writing, each with its outermost pool."""
        self._closing = Event()

        self._context = zmq.Context()
        self._socket = self._context.socket(zmq.ROUTER)
        self._socket.setsockopt(zmq.RCVHWM, QUEUE_LIMIT)
        self._socket.setsockopt(zmq.LINGER, 0)
        self._socket.bind("tcp://127.0.0.1:*")
        self.address = LogAddress(
            self._socket.getsockopt_string(zmq.LAST_ENDPOINT),
            secrets.token_hex(16),
            logger.level(level).no,
        )
        self._thread = Thread(target=self._run, name="LogCollector", daemon=True)
        self._thread.start()

    def put(self, line: LogLine) -> None:
        """Keep a line. Called from any thread."""
        if self._closing.is_set():
            return
        source = line.source
        with self._lock:
            self._wrote.add(source)
            if source.pool is not None:
                self._children[source.agent] = source.pool
        self.store.add(line)

    def finish(self, source: LogSource, lost: int = 0) -> None:
        """Take note that an attempt will write no more.

        Args:
            source: The attempt.
            lost: Its lines that were lost after the last one received.
        """
        if self._closing.is_set():
            return
        with self._lock:
            self._finished.add(source)
            self._children.pop(source.agent, None)
        if lost:
            self._add(source, "WARNING", "The last lines were not received", lost)

    def ended(self, source: LogSource, failure: str | None) -> None:
        """Take note that an attempt is over, whatever it could say.

        Its last lines may still be on their way, so what there is to add is
        added by the thread of the collector, once they came or had time to.

        Args:
            source: The attempt.
            failure: Why it failed, if the agent could not tell.
        """
        if self._closing.is_set():
            return
        with self._lock:
            deadline = time.monotonic() + END_GRACE
            self._ended.append((deadline, Ended(source, failure)))

    def is_writing(self, child: str) -> bool:
        """Tell whether a child of a pool has not said its last word yet."""
        with self._lock:
            return child in self._children

    def close(self) -> None:
        """Stop receiving. What comes later is ignored."""
        self._closing.set()
        self._thread.join()
        self._context.term()

    def _add(
        self, source: LogSource, level: str, message: str, not_received: int = 0
    ) -> None:
        self.store.add(
            LogLine(
                source,
                time.time(),
                level,
                ERROR_NO if level == "ERROR" else WARNING_NO,
                message,
                not_received=not_received,
                by_orchestrator=True,
            )
        )

    def _run(self) -> None:
        while not self._closing.is_set():
            if self._socket.poll(_POLL_MS):
                self._receive_waiting()
            self._settle()
        self._socket.close()

    def _receive_waiting(self) -> None:
        """Receive what is waiting, but look up now and then."""
        for _ in range(QUEUE_LIMIT):
            try:
                frames = self._socket.recv_multipart(zmq.NOBLOCK)
            except zmq.Again:
                return
            self._receive(frames)

    def _receive(self, frames: list[bytes]) -> None:
        code = self.address.code.encode()
        if len(frames) != 3 or not hmac.compare_digest(frames[1], code):
            return
        sender, _, data = frames
        if data == GOODBYE:
            # Never waits: a process that is already gone gets no answer.
            self._socket.send_multipart([sender, GOODBYE], zmq.NOBLOCK)
            return
        try:
            message = unpack(data)
        except (ValueError, TypeError):
            return
        if isinstance(message, LogLine):
            self.put(message)
        elif isinstance(message, Finished):
            self.finish(message.source, message.lost)
        else:
            self.ended(message.source, message.failure)

    def _settle(self) -> None:
        """Say what the attempts that are over could not."""
        with self._lock:
            now = time.monotonic()
            due = [
                ended
                for deadline, ended in self._ended
                if ended.source in self._finished or now >= deadline
            ]
            self._ended = [item for item in self._ended if item[1] not in due]
            cut_short = {
                ended.source
                for ended in due
                if ended.source in self._wrote and ended.source not in self._finished
            }
            for ended in due:
                self._forget(ended.source)
        for ended in due:
            source, failure = ended.source, ended.failure
            if failure is not None:
                missing = " (its last lines may be missing)"
                message = failure + (missing if source in cut_short else "")
                self._add(source, "ERROR", message)
            elif source in cut_short:
                self._add(source, "WARNING", "The last lines may be missing")

    def _forget(self, source: LogSource) -> None:
        """Drop what was noted of an attempt, and of its children if it is a pool."""
        gone = {source}
        if source.pool is None:
            gone |= {item for item in self._wrote if item.pool == source.agent}
            gone |= {item for item in self._finished if item.pool == source.agent}
        self._wrote -= gone
        self._finished -= gone
        for item in gone:
            self._children.pop(item.agent, None)
