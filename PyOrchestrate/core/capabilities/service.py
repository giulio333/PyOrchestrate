"""Names and agent-side transport for internal Services."""

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
import json
from threading import Lock
from time import time
from typing import TYPE_CHECKING, Any, TypeGuard
from uuid import uuid4

from PyOrchestrate.core.capabilities.errors import (
    AgentStoppingError,
    CapabilityError,
    received_error,
)
from PyOrchestrate.core.utilities.event import AgentEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage

if TYPE_CHECKING:
    from PyOrchestrate.core.agent.base_agent import BaseAgent
    from PyOrchestrate.core.utilities.agent_line import AgentLink


@dataclass(frozen=True)
class ServiceSpec:
    """Map a stable Service name to a workload in this orchestrator."""

    name: str
    workload: str


MAX_SERVICE_TIMEOUT = 1e9
# How often a call that waits looks at whether the agent has to stop.
_STOP_CHECK = 0.1


def valid_name(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value) and value.strip() == value


def valid_timeout(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 < value <= MAX_SERVICE_TIMEOUT
    )


def _line_closed() -> CapabilityError:
    return CapabilityError("The line with the orchestrator is closed", 503)


class ServiceClient:
    """Synchronous outbound calls of one agent generation, from any thread.

    The link of the agent hands over each reply, for the call waiting for that
    ``request_id``; one nobody waits for any more is dropped. When the agent is asked
    to stop, or ends, the waiting calls fail at once with 503 and no other call is
    accepted.
    """

    def __init__(self, agent: "BaseAgent", link: "AgentLink"):
        self._agent = agent
        self._link = link
        # Guards the fields below: a call is registered or refused atomically,
        # so none can be left waiting once the client is closed.
        self._lock = Lock()
        self._waiting: dict[str, Future[Any]] = {}
        self._listening = False
        self._closed: Callable[[], CapabilityError] | None = None

    @property
    def _stopping(self) -> bool:
        return self._agent.control_events.stop_event.is_set()

    def close(self) -> None:
        """Fail the waiting calls and refuse the next ones."""
        self._refuse_calls(AgentStoppingError)

    def call(
        self,
        service: str,
        capability: str,
        args: dict[str, Any],
        *,
        timeout: float,
    ) -> Any:
        if not valid_name(service) or not valid_name(capability):
            raise CapabilityError("Service and capability names must be nonempty", 400)
        if not valid_timeout(timeout):
            raise CapabilityError("Invalid timeout", 400)
        if not isinstance(args, dict) or any(not isinstance(key, str) for key in args):
            raise CapabilityError("Expected capability arguments by name", 400)
        try:
            arguments = json.dumps(args, allow_nan=False)
        except (TypeError, ValueError, RecursionError) as error:
            raise CapabilityError("Arguments must be JSON serializable", 400) from error
        return self._exchange(service, capability, arguments, timeout)

    def _exchange(
        self,
        service: str,
        capability: str,
        arguments: str,
        timeout: float,
    ) -> Any:
        request_id = uuid4().hex
        deadline = time() + timeout
        msg = ServiceMessage.create_status(
            self._agent.name, "request", AgentEvent.SERVICE_REQUEST.value
        )
        msg.payload.update(
            request_id=request_id,
            service=service,
            capability=capability,
            arguments=arguments,
            deadline=deadline,
        )
        reply = self._register(request_id)
        try:
            self._agent.send_message(msg)
            while True:
                left = max(0.0, deadline - time())
                try:
                    return reply.result(min(_STOP_CHECK, left))
                except TimeoutError:
                    pass
                error = self._reason_to_give_up(service, deadline)
                if error is None:
                    continue
                if self._forget(request_id):
                    raise error
                return reply.result()  # It was taken just before.
        finally:
            self._forget(request_id)

    def _reason_to_give_up(
        self, service: str, deadline: float
    ) -> CapabilityError | None:
        if self._stopping:
            return AgentStoppingError()
        if time() >= deadline:
            return CapabilityError(f"Service '{service}' call timed out", 504)
        return None

    def _register(self, request_id: str) -> "Future[Any]":
        with self._lock:
            if self._closed is not None:
                raise self._closed()
            if self._stopping:
                raise AgentStoppingError()
            if not self._listening:
                self._link.on_reply(self._receive)
                self._listening = True
            if self._link.closed:
                raise _line_closed()
            reply: Future[Any] = Future()
            self._waiting[request_id] = reply
            return reply

    def _forget(self, request_id: str) -> bool:
        """Stop waiting for a reply; False when it has already been taken."""
        with self._lock:
            return self._waiting.pop(request_id, None) is not None

    def _receive(self, msg: ServiceMessage | None) -> None:
        """Hand a reply to the call that waits for it; None means no others come."""
        if msg is None:
            self._refuse_calls(AgentStoppingError if self._stopping else _line_closed)
            return
        payload = msg.payload
        with self._lock:
            reply = self._waiting.pop(str(payload.get("request_id")), None)
        if reply is None:
            return
        if payload["code"]:
            error = received_error(
                payload["error"],
                payload["code"],
                payload["reason"],
                payload["error_data"],
            )
            error.interrupted = payload.get("interrupted", False)
            reply.set_exception(error)
        else:
            reply.set_result(payload["data"]["result"])

    def _refuse_calls(self, reason: Callable[[], CapabilityError]) -> None:
        """Fail the waiting calls and refuse the next ones."""
        with self._lock:
            if self._closed is None:
                self._closed = reason
            waiting = list(self._waiting.values())
            self._waiting.clear()
        for reply in waiting:
            reply.set_exception(reason())
