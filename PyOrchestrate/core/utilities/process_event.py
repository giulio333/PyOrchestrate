"""An event between processes that survives the death of a waiter."""

import multiprocessing
from multiprocessing.context import BaseContext
import time


class ProcessEvent:
    """A ``multiprocessing.Event`` whose ``set`` never waits for anyone.

    ``multiprocessing.Event.set`` blocks until every waiter confirms that it
    woke up. A process killed inside ``wait`` never does, so the orchestrator
    setting its stop event would hang forever. Here a waiter passes the wake-up
    on to the next one instead of answering to the setter.

    Args:
        ctx: Multiprocessing context to create the primitives in. Defaults to
            the current one.
    """

    def __init__(self, *, ctx: BaseContext | None = None) -> None:
        context = ctx or multiprocessing.get_context()
        self._flag = context.RawValue("b", 0)
        self._wakeup = context.Semaphore(0)

    def is_set(self) -> bool:
        """Return whether the event is set."""
        return bool(self._flag.value)

    def set(self) -> None:
        """Set the event and wake the waiters, without blocking."""
        if not self.is_set():
            self._flag.value = 1
            self._wakeup.release()

    def clear(self) -> None:
        """Reset the event, so that ``wait`` blocks again."""
        self._flag.value = 0
        while self._wakeup.acquire(False):
            pass

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the event is set or ``timeout`` seconds have passed.

        Returns:
            Whether the event is set.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.is_set():
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            if not self._wakeup.acquire(True, left):
                return self.is_set()
            # A wake-up left over from before clear() is dropped, not passed on.
            if self.is_set():
                self._wakeup.release()
        return True

    def __repr__(self) -> str:
        return f"<ProcessEvent {'set' if self.is_set() else 'unset'}>"
