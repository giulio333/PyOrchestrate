"""Serving an agent's capabilities from its request queue."""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from PyOrchestrate.core.capabilities.declaration import (
    CapabilitySpec,
    collect_capabilities,
)
from PyOrchestrate.core.capabilities.errors import (
    AgentStoppingError,
    CapabilityError,
    ServiceError,
    fields_of,
)
from PyOrchestrate.core.utilities.event import AgentEvent
from PyOrchestrate.core.utilities.messaging import MessageChannel, ServiceMessage

if TYPE_CHECKING:
    # base_agent imports this module: a runtime import here would be a cycle.
    from PyOrchestrate.core.agent.base_agent import BaseAgent

__all__ = ["CapabilityServer", "capability_request"]

_POLL_INTERVAL = 0.1
# Margin over the deadline for the reply to be sent; covers one idle poll.
_IDLE_JOIN = 0.5


def capability_request(
    request_id: str,
    capability: str,
    args: dict[str, Any],
    deadline: float,
    *,
    acknowledge_expiry: bool = False,
) -> ServiceMessage:
    """Build the message that asks an agent to run one of its capabilities.

    Args:
        request_id: Identifier the reply carries back.
        capability: Name of the capability (the method name).
        args: Arguments by name, as decoded from JSON.
        deadline: Absolute ``time.time()`` after which the request must not
            be executed any more.
        acknowledge_expiry: Report an expired queued request so the broker can
            release its execution reservation.

    Returns:
        A ``COMMAND`` message from ``"orchestrator"``.
    """
    return ServiceMessage(
        sender="orchestrator",
        type="COMMAND",
        payload={
            "request_id": request_id,
            "capability": capability,
            "args": args,
            "deadline": deadline,
            "acknowledge_expiry": acknowledge_expiry,
        },
        timestamp=datetime.now(),
    )


class CapabilityServer:
    """Daemon thread that runs the capability requests of one agent.

    Requests are taken from ``channel`` one at a time and answered on the
    agent's message channel with a ``capability_result`` status message. A
    request whose deadline has passed is dropped without calling the method.
    An exception in the method becomes an error reply, with the ``reason`` and the
    data of a :class:`ServiceError`; the thread keeps serving.
    """

    def __init__(self, agent: BaseAgent, channel: MessageChannel) -> None:
        """Prepare the server; nothing runs until :meth:`start`.

        Args:
            agent: The agent whose capabilities are served.
            channel: The request queue of the agent's current generation.
        """
        self._agent = agent
        self._channel = channel
        self._specs = collect_capabilities(type(agent))
        # Taken by the worker between receiving a request and starting it, and
        # by stop(): a request is either dropped or seen as in progress.
        self._lock = threading.Lock()
        self._stopping = False
        self._busy_until: Optional[float] = None
        self._thread = threading.Thread(
            target=self._serve, name=f"{agent.name}-capabilities", daemon=True
        )

    def start(self) -> None:
        """Start serving requests."""
        self._thread.start()

    def stop(self) -> None:
        """Stop taking requests and wait for the call in progress, if any.

        The wait lasts at most until the deadline of that call. Requests still
        in the queue are not executed. A thread still alive after the wait is
        left behind (it is a daemon) with a warning.
        """
        with self._lock:
            self._stopping = True
            busy_until = self._busy_until
        if self._thread.ident is None:
            return
        # Once the flag is set the worker starts nothing new, so the only wait
        # is for the call already running, bounded by its deadline.
        wait = _IDLE_JOIN
        if busy_until is not None:
            wait += max(0.0, busy_until - time.time())
        self._thread.join(timeout=wait)
        if self._thread.is_alive():
            self._agent.logger.warning(
                f"[{self._agent.name}] A capability call is still running after "
                "its deadline; the agent stops without waiting for it."
            )

    def _serve(self) -> None:
        while True:
            with self._lock:
                if self._stopping:
                    return
            try:
                msg = self._channel.receive(timeout=_POLL_INTERVAL)
            except (OSError, EOFError, ValueError):
                self._agent.logger.debug(
                    f"[{self._agent.name}] Capability queue closed; serving ended."
                )
                return
            if msg is None:
                continue
            with self._lock:
                if self._stopping:
                    return
                deadline = self._deadline_of(msg.payload)
                if time.time() >= deadline:
                    self._agent.logger.debug(
                        f"[{self._agent.name}] Dropped expired capability request "
                        f"{msg.payload.get('request_id')}."
                    )
                    if msg.payload.get("acknowledge_expiry"):
                        self._reply(
                            msg.payload.get("request_id"), ok=False, expired=True
                        )
                    continue
                self._busy_until = deadline
            try:
                self._handle(msg.payload)
            except Exception:
                self._agent.logger.exception(
                    f"[{self._agent.name}] Could not answer a capability request."
                )
            finally:
                with self._lock:
                    self._busy_until = None

    def _deadline_of(self, payload: dict[str, Any]) -> float:
        deadline = payload.get("deadline")
        if isinstance(deadline, (int, float)):
            return float(deadline)
        # No deadline given: allow the capability's own timeout from now.
        spec = self._spec_of(payload)
        return time.time() + (spec.timeout if spec is not None else _IDLE_JOIN)

    def _spec_of(self, payload: dict[str, Any]) -> Optional[CapabilitySpec]:
        name = payload.get("capability")
        return self._specs.get(name) if isinstance(name, str) else None

    def _handle(self, payload: dict[str, Any]) -> None:
        request_id = payload.get("request_id")
        spec = self._spec_of(payload)
        try:
            if spec is None:
                name = payload.get("capability")
                raise CapabilityError(f"Unknown capability '{name}'", 404)
            arguments = spec.build_arguments(payload.get("args") or {})
            value = getattr(self._agent, spec.name)(**arguments)
            result = spec.encode_result(value)
        except Exception as error:
            self._reply(request_id, ok=False, **self._told(error))
        else:
            self._reply(request_id, ok=True, result=result)

    @staticmethod
    def _told(error: Exception) -> dict[str, Any]:
        """Return the fields of the reply for what a capability raised."""
        if isinstance(error, ServiceError):
            try:
                return {"error": str(error), **fields_of(error)}
            except (TypeError, ValueError) as invalid:
                error = invalid
        told: dict[str, Any] = {
            "error_type": type(error).__name__,
            "error": str(error),
        }
        if isinstance(error, AgentStoppingError):
            # Only the orchestrator knows whether it was asked to, or stops by itself.
            told["stopping"] = True
        elif isinstance(error, CapabilityError) and error.interrupted:
            told["interrupted"] = True
        return told

    def _reply(self, request_id: Any, *, ok: bool, **fields: Any) -> None:
        msg = ServiceMessage.create_status(
            sender=self._agent.name,
            status="success" if ok else "error",
            event_name=AgentEvent.CAPABILITY_RESULT.value,
            generation_id=self._agent.generation_id,
        )
        msg.payload.update(request_id=request_id, ok=ok, **fields)
        self._agent.send_message(msg)
