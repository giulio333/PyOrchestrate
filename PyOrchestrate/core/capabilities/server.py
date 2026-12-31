"""Serving the capability calls of an agent."""

from __future__ import annotations

import asyncio
from queue import SimpleQueue
import threading
import time
from typing import TYPE_CHECKING, Optional

from PyOrchestrate.core.capabilities.declaration import collect_capabilities
from PyOrchestrate.core.capabilities.errors import (
    AgentStoppingError,
    CapabilityError,
    ServiceError,
    checked_error,
)
from PyOrchestrate.core.messages import CallError, CapabilityCall, CapabilityResult

if TYPE_CHECKING:
    # base_agent imports this module: a runtime import here would be a cycle.
    from PyOrchestrate.core.agent.base_agent import BaseAgent

__all__ = ["CapabilityServer"]

# Seconds for a reply to be sent, beyond the deadline of its call.
_REPLY_MARGIN = 0.5
# Seconds between two looks at whether the call in progress has ended.
_STOP_CHECK = 0.01


class CapabilityServer:
    """Daemon thread that runs the capability calls of one agent.

    Calls are taken from ``calls`` one at a time and answered through the agent with
    a ``CapabilityResult``. A call whose deadline has passed is dropped without
    running the method. An exception in the method becomes the error of the answer,
    with the ``reason`` and the data of a :class:`ServiceError`; the thread keeps
    serving. It sleeps until there is a call.
    """

    def __init__(
        self, agent: BaseAgent, calls: SimpleQueue[CapabilityCall | None]
    ) -> None:
        """Prepare the server; nothing runs until :meth:`start`.

        Args:
            agent: The agent whose capabilities are served.
            calls: Where the calls arrive, from the link of the agent. None ends the
                serving.
        """
        self._agent = agent
        self._calls = calls
        self._specs = collect_capabilities(type(agent))
        # Taken by the worker between receiving a call and starting it, and by
        # stop(): a call is either dropped or seen as in progress.
        self._lock = threading.Lock()
        self._stopping = False
        self._busy_until: Optional[float] = None
        self._thread = threading.Thread(
            target=self._serve, name=f"{agent.name}-capabilities", daemon=True
        )

    def start(self) -> None:
        """Start serving calls."""
        self._thread.start()

    def stop(self) -> None:
        """Stop taking calls and wait for the one in progress, if any.

        The wait lasts at most until the deadline of that call. Calls still in the
        queue are not executed. A thread still alive after the wait is
        left behind (it is a daemon) with a warning.
        """
        wait = self._refuse_calls()
        if self._thread.ident is not None:
            self._thread.join(timeout=wait)
        self._tell_if_running()

    async def stop_async(self) -> None:
        """Do the same as :meth:`stop`, for a call that runs in this event loop.

        It starts no thread: Python refuses them once the main program has ended.
        """
        limit = time.monotonic() + self._refuse_calls()
        while self._thread.is_alive() and time.monotonic() < limit:
            await asyncio.sleep(_STOP_CHECK)
        self._tell_if_running()

    def _refuse_calls(self) -> float:
        """Take no more calls, and return how long to wait for the one in progress."""
        with self._lock:
            self._stopping = True
            busy_until = self._busy_until
        self._calls.put(None)
        # Once the flag is set the worker starts nothing new, so the only wait
        # is for the call already running, bounded by its deadline.
        if busy_until is None:
            return _REPLY_MARGIN
        return _REPLY_MARGIN + max(0.0, busy_until - time.time())

    def _tell_if_running(self) -> None:
        if self._thread.is_alive():
            self._agent.logger.warning(
                f"[{self._agent.name}] A capability call is still running after "
                "its deadline; the agent stops without waiting for it."
            )

    def _serve(self) -> None:
        while (call := self._calls.get()) is not None:
            with self._lock:
                if self._stopping:
                    return
                if time.time() >= call.deadline:
                    self._agent.logger.debug(
                        f"[{self._agent.name}] Dropped expired capability call "
                        f"{call.request_id}."
                    )
                    # The orchestrator counts this agent as busy until it knows.
                    self._agent.send_message(
                        CapabilityResult(call.request_id, expired=True)
                    )
                    continue
                self._busy_until = call.deadline
            try:
                self._agent.send_message(self._run(call))
            except Exception:
                self._agent.logger.exception(
                    f"[{self._agent.name}] Could not answer a capability call."
                )
            finally:
                with self._lock:
                    self._busy_until = None

    def _run(self, call: CapabilityCall) -> CapabilityResult:
        try:
            spec = self._specs.get(call.capability)
            if spec is None:
                raise CapabilityError(f"Unknown capability '{call.capability}'", 404)
            arguments = spec.build_arguments(call.args)
            method = getattr(self._agent, spec.name)
            value = self._agent._pyorchestrate_answer(method, arguments)
            return CapabilityResult(call.request_id, spec.encode_result(value))
        except Exception as error:
            return CapabilityResult(
                call.request_id,
                error=_told(error),
                stopping=isinstance(error, AgentStoppingError),
            )


def _told(error: Exception) -> CallError:
    """Return what the caller is told of an exception of a capability.

    Only an expected error reaches it as it is.
    """
    if isinstance(error, ServiceError):
        try:
            return checked_error(error)
        except (TypeError, ValueError) as invalid:
            error = invalid
    interrupted = isinstance(error, CapabilityError) and error.interrupted
    return CallError(500, f"{type(error).__name__}: {error}", interrupted=interrupted)
