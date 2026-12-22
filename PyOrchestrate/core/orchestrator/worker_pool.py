"""Exact-key capacity reservations."""

from threading import Lock

from PyOrchestrate.core.attempt import AttemptKey


class WorkerPoolScheduler:
    """Reserve and release worker slots independently of scheduling policy."""

    def __init__(self, max_workers: int):
        self.max_workers = max_workers
        self._slots: set[AttemptKey] = set()
        self._lock = Lock()

    @property
    def occupied_count(self) -> int:
        with self._lock:
            return len(self._slots)

    def resize(self, max_workers: int) -> None:
        """Change the capacity; slots already reserved are kept until released."""
        with self._lock:
            self.max_workers = max_workers

    def try_reserve(self, key: AttemptKey) -> bool:
        with self._lock:
            if key in self._slots or len(self._slots) >= self.max_workers:
                return False
            self._slots.add(key)
            return True

    def release(self, key: AttemptKey) -> bool:
        with self._lock:
            if key not in self._slots:
                return False
            self._slots.remove(key)
            return True
