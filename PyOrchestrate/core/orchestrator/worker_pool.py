"""Worker-pool capacity reservation and agent scheduling."""

import threading
import time
from concurrent.futures import Future
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.orchestrator.lifecycle_manager import LifecycleStartResult
from PyOrchestrate.core.orchestrator.memory import AgentStartAttempt

if TYPE_CHECKING:
    from PyOrchestrate.core.orchestrator.lifecycle_manager import AgentLifecycleManager


class WorkerStartStatus(Enum):
    """Scheduler-level outcome of a start request."""

    STARTED = "started"
    QUEUED = "queued"
    CANCELLED = "cancelled"
    FAILED_CLEAN = "failed_clean"
    FAILED_LIVE = "failed_live"


@dataclass(frozen=True)
class WorkerStartResult:
    """Typed scheduler result that preserves lifecycle failure semantics."""

    status: WorkerStartStatus
    reason: str | None = None

    @property
    def started(self) -> bool:
        return self.status is WorkerStartStatus.STARTED

    @property
    def queued(self) -> bool:
        return self.status is WorkerStartStatus.QUEUED


@dataclass(slots=True)
class _Reservation:
    attempt: AgentStartAttempt
    status: WorkerStartStatus | None = None

    @property
    def agent_name(self) -> str:
        return self.attempt.agent_name

    @property
    def phase(self) -> WorkerStartStatus | None:
        if self.status is None and self.attempt.runtime.expired:
            return WorkerStartStatus.FAILED_LIVE
        return self.status


class WorkerPoolScheduler:
    """Own slot reservations and dispatch the current FIFO of start intents."""

    def __init__(
        self,
        max_workers: int,
        lifecycle_manager: "AgentLifecycleManager",
        logger,
        on_admission: Callable[[], None] | None = None,
    ):
        self.max_workers = max_workers
        self.lifecycle_manager = lifecycle_manager
        self.logger = logger
        self._on_admission = on_admission
        self._slots: dict[AttemptKey, _Reservation | None] = {}
        self._waiting_queue: deque[str] = deque()
        self._accepting_starts = True
        self._lock = threading.RLock()

    @property
    def occupied_count(self) -> int:
        with self._lock:
            return len(self._slots)

    def try_reserve(self, key: AttemptKey) -> bool:
        """Reserve one slot for an exact key while admission is open."""
        with self._lock:
            if (
                not self._accepting_starts
                or key in self._slots
                or len(self._slots) >= self.max_workers
            ):
                return False
            self._slots[key] = None
            return True

    def release(self, key: AttemptKey) -> bool:
        """Release only this reservation. Scheduling is a separate operation."""
        with self._lock:
            if key not in self._slots:
                return False
            del self._slots[key]
            return True

    def attempt_for(self, key: AttemptKey) -> AgentStartAttempt | None:
        with self._lock:
            reservation = self._slots.get(key)
            return reservation.attempt if reservation is not None else None

    def can_start_agent(self) -> bool:
        with self._lock:
            return self._accepting_starts and len(self._slots) < self.max_workers

    def _find(self, agent_name: str) -> _Reservation | None:
        return next(
            (
                slot
                for slot in self._slots.values()
                if slot and slot.agent_name == agent_name
            ),
            None,
        )

    def tracks_agent(self, agent_name: str) -> bool:
        with self._lock:
            return self._find(agent_name) is not None

    def is_started(self, agent_name: str) -> bool:
        with self._lock:
            slot = self._find(agent_name)
            return slot is not None and slot.status is WorkerStartStatus.STARTED

    def is_starting(self, agent_name: str) -> bool:
        with self._lock:
            slot = self._find(agent_name)
            return slot is not None and slot.status is None

    def is_queued(self, agent_name: str) -> bool:
        with self._lock:
            return agent_name in self._waiting_queue

    def _reserve_agent(self, agent_name: str) -> AgentStartAttempt:
        attempt = self.lifecycle_manager.prepare_start(agent_name)
        if not self.try_reserve(attempt.key):
            raise RuntimeError(f"No slot available for '{agent_name}'.")
        self._slots[attempt.key] = _Reservation(attempt)
        return attempt

    def start_agent(self, agent_name: str) -> WorkerStartResult:
        """Reserve a slot or enter the FIFO. Wait only for bounded startup."""
        self.lifecycle_manager.get_agent(agent_name)
        with self._lock:
            if not self._accepting_starts:
                raise RuntimeError(
                    "Worker pool is stopping and cannot accept new starts."
                )
            if self.tracks_agent(agent_name):
                raise RuntimeError(f"Agent '{agent_name}' is already active.")
            if self._waiting_queue or len(self._slots) >= self.max_workers:
                if agent_name not in self._waiting_queue:
                    self._waiting_queue.append(agent_name)
                return WorkerStartResult(WorkerStartStatus.QUEUED)
            attempt = self._reserve_agent(agent_name)

        result = self._launch(attempt)
        timeout = (
            None
            if attempt.deadline == float("inf")
            else max(0.0, attempt.deadline - time.monotonic())
        )
        try:
            return result.result(timeout)
        except TimeoutError:
            if result.done():
                return result.result()
            return WorkerStartResult(WorkerStartStatus.FAILED_LIVE, "startup timed out")

    def _launch(self, attempt: AgentStartAttempt) -> Future[WorkerStartResult]:
        # Every launcher owns a slot until it settles. A constructor that never
        # returns cannot create additional launchers or keep Python alive.
        future: Future[WorkerStartResult] = Future()

        def run() -> None:
            try:
                future.set_result(
                    self._start_reserved_agent(attempt.agent_name, attempt)
                )
            except BaseException as error:
                future.set_exception(error)
                self.logger.error(f"Startup of '{attempt.agent_name}' raised: {error}")

        try:
            if self._on_admission is not None:
                self._on_admission()
            threading.Thread(
                target=run, name=f"Launch:{attempt.agent_name}", daemon=True
            ).start()
        except BaseException as error:
            self.lifecycle_manager.abandon_start(attempt, error)
            future.set_exception(error)
        return future

    def _start_reserved_agent(
        self, agent_name: str, attempt: AgentStartAttempt
    ) -> WorkerStartResult:
        try:
            lifecycle_result = self.lifecycle_manager.execute_start(agent_name, attempt)
        except BaseException:
            with self._lock:
                slot = self._slots.get(attempt.key)
                if slot is not None:
                    slot.status = WorkerStartStatus.FAILED_LIVE
            raise

        result = self._classify_lifecycle_result(lifecycle_result)
        with self._lock:
            slot = self._slots.get(attempt.key)
            if slot is not None:
                slot.status = result.status
        return result

    @staticmethod
    def _classify_lifecycle_result(result: LifecycleStartResult) -> WorkerStartResult:
        return WorkerStartResult(WorkerStartStatus(result.status.value), result.reason)

    def dispatch_waiting(self) -> None:
        """Dispatch the current FIFO while there is capacity and admission is open."""
        with self._lock:
            while self._waiting_queue and self.can_start_agent():
                agent_name = self._waiting_queue.popleft()
                try:
                    attempt = self._reserve_agent(agent_name)
                except Exception as error:
                    self.logger.error(f"Cannot prepare '{agent_name}': {error}")
                    continue
                self._launch(attempt)

    def stop_agent(self, agent_name: str) -> None:
        """Cancel a queued request or stop the exact admitted attempt."""
        with self._lock:
            if agent_name in self._waiting_queue:
                self._waiting_queue.remove(agent_name)
            slot = self._find(agent_name)
        if slot is not None:
            self.lifecycle_manager.request_stop(slot.attempt.key)

    def _close_admissions(self) -> None:
        with self._lock:
            self._accepting_starts = False
            self._waiting_queue.clear()

    def stop_all(self) -> None:
        self._close_admissions()
        self.lifecycle_manager.stop_all(background=True)

    def shutdown_all(self, timeout: float | None = None) -> list[str]:
        self._close_admissions()
        return self.lifecycle_manager.shutdown_all(timeout=timeout)

    @property
    def all_finished(self) -> bool:
        with self._lock:
            return not self._slots and not self._waiting_queue

    @property
    def queue_size(self) -> int:
        with self._lock:
            return len(self._waiting_queue)

    @property
    def running_count(self) -> int:
        return self.get_stats()["running"]

    def get_stats(self) -> dict:
        with self._lock:
            names: dict[WorkerStartStatus | None, list[str]] = {}
            for slot in self._slots.values():
                if slot is not None:
                    names.setdefault(slot.phase, []).append(slot.agent_name)
            started = sorted(names.get(WorkerStartStatus.STARTED, ()))
            starting = sorted(names.get(None, ()))
            quarantined = sorted(names.get(WorkerStartStatus.FAILED_LIVE, ()))
            return {
                "running": len(started) + len(quarantined),
                "starting": len(starting),
                "queued": len(self._waiting_queue),
                "quarantined": len(quarantined),
                "max_workers": self.max_workers,
                "capacity_used": f"{len(self._slots)}/{self.max_workers}",
                "started_agents": started,
                "starting_agents": starting,
                "quarantined_agents": quarantined,
            }
