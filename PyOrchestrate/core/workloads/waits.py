"""Waiting for a workload to be ready or to end."""

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from threading import Lock

from PyOrchestrate.core.workloads.state import WorkloadSnapshot


@dataclass(eq=False)
class _Wait:
    name: str
    answer: Future[WorkloadSnapshot] = field(default_factory=Future)


def has_arrived(snapshot: WorkloadSnapshot) -> bool:
    """Tell whether a Job has ended, or a Deployment has the replicas it wants ready."""
    if snapshot.desired_replicas is None:
        return snapshot.result is not None
    return snapshot.ready >= snapshot.desired_replicas


def describe_delay(snapshot: WorkloadSnapshot, timeout: float) -> str:
    """Say where a workload is after a wait in vain, and why if it is known."""
    if snapshot.desired_replicas is None:
        state = "has not ended"
    else:
        ready = f"{snapshot.ready} of {snapshot.desired_replicas}"
        state = f"has {ready} replicas ready"
    why = ", ".join(f"{item.name!r} {item.reason}" for item in snapshot.waiting_for)
    if not why and snapshot.reason:
        why = snapshot.reason
    elif not why and snapshot.queued:
        why = "it waits for a worker slot"
    return f"{snapshot.name!r} {state} after {timeout} s" + (f": {why}" if why else "")


class WorkloadWaits:
    """The threads that wait for a workload, woken by whoever publishes the snapshots.

    Each gets the very snapshot that ended its wait. So a run that ends and is started
    again at once is not missed, as it would be by looking again after a while.
    """

    def __init__(self, look: Callable[[str], WorkloadSnapshot | None]):
        """
        Args:
            look: Returns the snapshot that ends the wait for a workload, or None if it
                goes on. It raises if the wait cannot end.
        """
        self._look = look
        self._lock = Lock()
        self._waits: list[_Wait] = []

    def wait(self, name: str, timeout: float | None) -> WorkloadSnapshot | None:
        """Block until the wait for a workload ends; None if the time is over."""
        wait = _Wait(name)
        with self._lock:
            # Under the lock: what is published from now on finds it in the list.
            if not self._settle(wait):
                self._waits.append(wait)
        try:
            return wait.answer.result(timeout)
        except TimeoutError:
            return None
        finally:
            with self._lock:
                if wait in self._waits:
                    self._waits.remove(wait)

    def published(self) -> None:
        """Wake those whose wait is over. Called after new snapshots are published."""
        with self._lock:
            self._waits = [wait for wait in self._waits if not self._settle(wait)]

    def _settle(self, wait: _Wait) -> bool:
        try:
            snapshot = self._look(wait.name)
        except Exception as error:
            wait.answer.set_exception(error)
            return True
        if snapshot is None:
            return False
        wait.answer.set_result(snapshot)
        return True
