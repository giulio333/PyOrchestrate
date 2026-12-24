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
from PyOrchestrate.core.logs.wire import GOODBYE, unpack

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


@dataclass(frozen=True)
class _Ended:
    source: LogSource
    failure: str | None
    deadline: float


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
        self._ended: list[_Ended] = []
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
        with self._lock:
            self._wrote.add(line.source)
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
            self._ended.append(_Ended(source, failure, deadline))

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
        else:
            self.finish(*message)

    def _settle(self) -> None:
        """Say what the attempts that are over could not."""
        with self._lock:
            now = time.monotonic()
            due = [
                item
                for item in self._ended
                if item.source in self._finished or now >= item.deadline
            ]
            self._ended = [item for item in self._ended if item not in due]
            cut_short = {
                item.source
                for item in due
                if item.source in self._wrote and item.source not in self._finished
            }
            for item in due:
                self._wrote.discard(item.source)
                self._finished.discard(item.source)
        for source, failure in ((item.source, item.failure) for item in due):
            if failure is not None:
                missing = " (its last lines may be missing)"
                message = failure + (missing if source in cut_short else "")
                self._add(source, "ERROR", message)
            elif source in cut_short:
                self._add(source, "WARNING", "The last lines may be missing")
