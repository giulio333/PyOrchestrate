"""Track launch settlement, logical outcomes and physical exits."""

import multiprocessing
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from multiprocessing.connection import Connection
from typing import TYPE_CHECKING

from PyOrchestrate.core.attempt import AttemptKey, AttemptOutcome, OutcomeKind

if TYPE_CHECKING:
    from PyOrchestrate.core.agent.base_agent import AgentProtocol


@dataclass(frozen=True, slots=True)
class TerminalAttempt:
    """How an attempt ended.

    Attributes:
        key: The attempt.
        outcome: What it came to.
        exit_code: That of its process. None for a thread.
        unexplained: Whether its process ended by itself without telling of a failure,
            as when it is killed: nobody has written why.
    """

    key: AttemptKey
    outcome: AttemptOutcome
    exit_code: int | None = None
    unexplained: bool = False


class ThreadOutcome:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._value: AttemptOutcome | None = None

    def publish(self, outcome: AttemptOutcome) -> None:
        with self._lock:
            self._value = outcome

    def read(self) -> AttemptOutcome | None:
        with self._lock:
            return self._value

    def close(self) -> None:
        pass


@dataclass(slots=True)
class ProcessOutcomeWriter:
    connection: Connection

    def publish(self, outcome: AttemptOutcome) -> None:
        reason = (outcome.reason or "").encode("utf-8")
        kind = outcome.kind.value.encode("ascii")
        retry = b"1" if outcome.retry else b"0"
        with suppress(BrokenPipeError):  # The orchestrator has died.
            self.connection.send_bytes(b"\0".join((kind, retry, reason)))

    def close(self) -> None:
        self.connection.close()


@dataclass(slots=True)
class ProcessOutcomeReader:
    connection: Connection

    def read(self) -> AttemptOutcome | None:
        try:
            if self.connection.poll():
                kind, retry, reason = self.connection.recv_bytes(134).split(b"\0", 2)
                return AttemptOutcome(
                    OutcomeKind(kind.decode("ascii")),
                    reason.decode() or None,
                    retry == b"1",
                )
        except (EOFError, OSError, ValueError):
            return None
        return None

    def close(self) -> None:
        self.connection.close()


class RuntimeAttempt:
    """Parent-owned launch state. The launcher publishes settlement last."""

    def __init__(self, key: AttemptKey, agent_name: str, deadline: float) -> None:
        self.key = key
        self.agent_name = agent_name
        self.deadline = deadline
        self.settled = threading.Event()
        self.committed = False
        self.exited_before_ack = False
        self.stop_requested = threading.Event()
        self.handle: AgentProtocol | None = None
        self._reader: ThreadOutcome | ProcessOutcomeReader | None = None
        self._parent_writer: ProcessOutcomeWriter | None = None
        self._launch_outcome: AttemptOutcome | None = None

    @property
    def expired(self) -> bool:
        return not self.settled.is_set() and time.monotonic() >= self.deadline

    def open_outcome(self, process: bool) -> ThreadOutcome | ProcessOutcomeWriter:
        if process:
            reader, writer = multiprocessing.Pipe(duplex=False)
            self._reader = ProcessOutcomeReader(reader)
            self._parent_writer = ProcessOutcomeWriter(writer)
            return self._parent_writer
        self._reader = ThreadOutcome()
        return self._reader

    def close_parent_writer(self) -> None:
        if self._parent_writer is not None:
            self._parent_writer.close()
            self._parent_writer = None

    def settle(self, outcome: AttemptOutcome | None) -> None:
        self.close_parent_writer()
        self._launch_outcome = outcome
        self.settled.set()

    def observe_exit(self) -> TerminalAttempt | None:
        if not self.settled.is_set():
            return None
        handle = self.handle
        if handle is not None and handle.is_alive():
            return None
        exit_code = getattr(handle, "exitcode", None)
        reported = None
        if self._reader is not None:
            try:
                reported = self._reader.read()
            finally:
                self._reader.close()
        outcome = self._launch_outcome
        unexplained = False
        if outcome is None:
            if exit_code and self.stop_requested.is_set():
                outcome = AttemptOutcome(OutcomeKind.CANCELLED)
            elif exit_code:
                outcome = AttemptOutcome(
                    OutcomeKind.FAILED,
                    f"Process exited unexpectedly with exit code {exit_code}",
                )
                unexplained = reported is None or reported.kind is not outcome.kind
            else:
                outcome = reported or AttemptOutcome(
                    OutcomeKind.CANCELLED
                    if self.stop_requested.is_set()
                    else OutcomeKind.UNCONFIRMED
                )
        return TerminalAttempt(self.key, outcome, exit_code, unexplained)


class RuntimeMonitor:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._reported_expiry: set[AttemptKey] = set()
        self._attempts: dict[AttemptKey, RuntimeAttempt] = {}

    def track(self, attempt: RuntimeAttempt) -> None:
        with self._lock:
            self._attempts[attempt.key] = attempt

    def get(self, key: AttemptKey) -> RuntimeAttempt | None:
        with self._lock:
            return self._attempts.get(key)

    def expired_starts(self) -> tuple[AttemptKey, ...]:
        """Report each elapsed startup budget once while launch is unsettled."""
        with self._lock:
            expired = tuple(
                key
                for key, attempt in self._attempts.items()
                if key not in self._reported_expiry and attempt.expired
            )
            self._reported_expiry.update(expired)
            return expired

    def scan(self) -> tuple[TerminalAttempt, ...]:
        """Return each settled, physically exited attempt once."""
        finished = []
        with self._scan_lock:
            with self._lock:
                attempts = tuple(self._attempts.values())
            for attempt in attempts:
                terminal = attempt.observe_exit()
                if terminal is not None:
                    with self._lock:
                        del self._attempts[attempt.key]
                        self._reported_expiry.discard(attempt.key)
                    finished.append(terminal)
        return tuple(finished)
