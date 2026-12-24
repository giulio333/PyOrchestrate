"""The side of the agent: from its logger to the collector."""

from collections import Counter, deque
from collections.abc import Callable
from dataclasses import replace
import os
from threading import Lock
import time
from typing import TYPE_CHECKING, TypeAlias

from loguru import logger
import zmq

from PyOrchestrate.core.logs.collector import QUEUE_LIMIT, LogAddress, LogCollector
from PyOrchestrate.core.logs.line import (
    ERROR_NO,
    WARNING_NO,
    Crash,
    LogLine,
    LogSource,
    line_of,
)
from PyOrchestrate.core.logs.wire import GOODBYE, Ended, Finished, pack

if TYPE_CHECKING:
    from loguru import Logger, Message

ASIDE_LIMIT = 100
"""Errors that wait for room in the queue; other lines are dropped at once."""
CLOSE_TIMEOUT = 1.0
"""Seconds an agent that ends may take to send what is left."""
_ENDED_TIMEOUT = 0.2
"""Seconds the orchestrator of a pool waits for room to say that a child ended."""
_ATTEMPT = "pyorchestrate_attempt"
_RESET = "The agent removed the sinks of loguru: what it wrote later is not here"

LogTarget: TypeAlias = LogCollector | LogAddress
"""Where lines go: straight to the collector in its own process, else its address."""


class _ProcessOutlet:
    """The connection of a process to the collector, shared by its agents.

    Nothing here waits for room in the queue but ``finish`` and ``close``.
    """

    def __init__(self, address: LogAddress) -> None:
        self.users = 0
        self._code = address.code.encode()
        self._lock = Lock()
        self._aside: deque[LogLine] = deque()
        self._lost: Counter[LogSource] = Counter()
        # Its own context: one inherited by a fork cannot be used.
        self._context = zmq.Context()
        self._socket = self._context.socket(zmq.DEALER)
        self._socket.setsockopt(zmq.SNDHWM, QUEUE_LIMIT)
        self._socket.connect(address.endpoint)

    def put(self, line: LogLine) -> None:
        """Send a line, or set it aside if it is an error, or drop it."""
        with self._lock:
            if self._send_aside() and self._send_line(line):
                return
            if line.level_no < ERROR_NO:
                self._lost[line.source] += 1
                return
            self._aside.append(line)
            if len(self._aside) > ASIDE_LIMIT:
                self._lost[self._aside.popleft().source] += 1

    def finish(self, source: LogSource, deadline: float) -> None:
        """Send what is left of an attempt and say that it is all."""

        def send_end() -> bool:
            # An error that was set aside takes the count of what was lost with it.
            if not self._send_aside():
                return False
            if not self._send(pack(Finished(source, self._lost[source]))):
                return False
            del self._lost[source]
            return True

        self._try_until(deadline, send_end)

    def tell(self, ended: Ended) -> None:
        """Say that an attempt is over, whatever its agent could send."""
        self._try_until(
            time.monotonic() + _ENDED_TIMEOUT, lambda: self._send(pack(ended))
        )

    def close(self, deadline: float) -> None:
        """Close the connection once the collector has read everything.

        Called when no agent uses it any more: the others would wait.
        """
        if self._try_until(deadline, lambda: self._send(GOODBYE)):
            self._socket.poll(_milliseconds_to(deadline))
        self._context.destroy(linger=0)

    def _try_until(self, deadline: float, attempt: Callable[[], bool]) -> bool:
        """Repeat an attempt that finds no room, leaving the others theirs."""
        while True:
            with self._lock:
                if attempt():
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)

    def _send_aside(self) -> bool:
        while self._aside:
            if not self._send_line(self._aside[0]):
                return False
            self._aside.popleft()
        return True

    def _send_line(self, line: LogLine) -> bool:
        lost = self._lost[line.source]
        if not self._send(pack(replace(line, not_received=lost))):
            return False
        del self._lost[line.source]
        return True

    def _send(self, message: bytes) -> bool:
        try:
            self._socket.send_multipart([self._code, message], zmq.NOBLOCK)
        except zmq.Again:
            return False
        return True


def _milliseconds_to(deadline: float) -> int:
    return max(0, int((deadline - time.monotonic()) * 1000))


_outlets: dict[tuple[int, str], _ProcessOutlet] = {}
"""By process and endpoint: a forked process does not use what it inherits."""
_outlets_lock = Lock()

if hasattr(os, "register_at_fork"):  # Not on Windows, which has no fork.
    os.register_at_fork(
        before=_outlets_lock.acquire,
        after_in_parent=_outlets_lock.release,
        after_in_child=_outlets_lock.release,
    )


def _join_outlet(address: LogAddress) -> _ProcessOutlet:
    key = (os.getpid(), address.endpoint)
    with _outlets_lock:
        outlet = _outlets.get(key)
        if outlet is None:
            outlet = _outlets[key] = _ProcessOutlet(address)
        outlet.users += 1
        return outlet


def _leave_outlet(address: LogAddress, deadline: float) -> None:
    key = (os.getpid(), address.endpoint)
    with _outlets_lock:
        outlet = _outlets[key]
        outlet.users -= 1
        if outlet.users:
            return
        del _outlets[key]
    outlet.close(deadline)


class AgentLogs:
    """The lines of one attempt, on their way to the collector.

    It is made by the orchestrator and travels with the agent, so until
    ``attach`` it holds nothing that cannot be pickled. Nothing it does raises: the
    outcome of the agent does not depend on its logs.
    """

    def __init__(self, source: LogSource, target: LogTarget) -> None:
        self.source = source
        self.target = target
        self._sink: int | None = None
        self._deliver: Callable[[LogLine], None] | None = None
        self._outlet: _ProcessOutlet | None = None
        self._pid = 0

    def attach(self, log: "Logger", level: str | int) -> "Logger":
        """Send what is written from now on with the logger that is returned.

        Args:
            log: The logger of the agent.
            level: The level of the agent. The collector may ask for a higher one.

        Returns:
            The logger the agent has to use. What others write is not sent. It is
            the same one if its lines cannot be sent, as those of a logger of
            another library that the agent chose for itself.
        """
        if not isinstance(log, type(logger)):
            return log
        try:
            return self._attach(log, level)
        except Exception:
            if self._outlet is not None and isinstance(self.target, LogAddress):
                _leave_outlet(self.target, 0)
            return log

    def _attach(self, log: "Logger", level: str | int) -> "Logger":
        number = level if isinstance(level, int) else logger.level(level).no
        target = self.target
        if isinstance(target, LogAddress):
            lowest = target.level_no
            self._outlet = _join_outlet(target)
            deliver = self._outlet.put
        else:
            lowest = target.address.level_no
            deliver = target.put
        source = self.source
        attempt = f"{source.agent} {source.instance_id} {source.generation}"
        pid = os.getpid()

        def write(message: "Message") -> None:
            # A process that the agent forks has a copy of the locks, which may be
            # held, and of the connection, which it cannot use.
            if os.getpid() == pid:
                deliver(line_of(message.record, source))

        self._sink = logger.add(
            write,
            level=max(lowest, number),
            filter=lambda record: record["extra"].get(_ATTEMPT) == attempt,
            format=lambda _: "",
            backtrace=False,
            diagnose=False,
        )
        self._deliver, self._pid = deliver, pid
        return log.bind(**{_ATTEMPT: attempt})

    def with_crash(self, log: "Logger", error: BaseException) -> "Logger":
        """Return the logger to say with that the agent failed, and why."""
        if self._sink is None or not isinstance(log, type(logger)):
            return log
        return log.bind(crash=Crash(error))

    def close(self) -> None:
        """Send what is left, for one second at most."""
        if self._sink is None or self._deliver is None or os.getpid() != self._pid:
            return
        deadline = time.monotonic() + CLOSE_TIMEOUT
        sink, self._sink = self._sink, None
        try:
            try:
                logger.remove(sink)
            except ValueError:
                # With logger.remove() or LoggerFactory.close_all().
                self._deliver(_warning(self.source, _RESET))
            if isinstance(self.target, LogAddress):
                assert self._outlet is not None
                self._outlet.finish(self.source, deadline)
                _leave_outlet(self.target, deadline)
            else:
                self.target.finish(self.source)
        except Exception:
            pass


def _warning(source: LogSource, message: str) -> LogLine:
    return LogLine(source, time.time(), "WARNING", WARNING_NO, message)


def tell_ended(target: LogTarget, source: LogSource, failure: str | None) -> None:
    """Take note that an attempt is over, whatever it could say.

    Args:
        target: Where the lines of this process go.
        source: The attempt.
        failure: Why it failed, None if it did not.
    """
    if isinstance(target, LogCollector):
        target.ended(source, failure)
        return
    with _outlets_lock:
        # Of the pool this process runs, which closes it after its children.
        outlet = _outlets.get((os.getpid(), target.endpoint))
    if outlet is not None:
        outlet.tell(Ended(source, failure))


def logs_for(target: LogTarget, source: LogSource, *, process: bool) -> AgentLogs:
    """Prepare the logs of an attempt.

    Args:
        target: Where the lines of this process go.
        source: The attempt.
        process: Whether the agent runs in a process of its own.
    """
    if process and isinstance(target, LogCollector):
        target = target.address
    return AgentLogs(source, target)
