"""Names and agent-side transport for internal Services."""

from dataclasses import dataclass
import json
from threading import Lock
from time import time
from typing import TYPE_CHECKING, Any, TypeGuard
from uuid import uuid4

from PyOrchestrate.core.capabilities.errors import CapabilityError
from PyOrchestrate.core.utilities.event import AgentEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage

if TYPE_CHECKING:
    from PyOrchestrate.core.agent.base_agent import BaseAgent
    from PyOrchestrate.core.utilities.messaging import MessageChannel


@dataclass(frozen=True)
class ServiceSpec:
    """Map a stable Service name to a workload in this orchestrator."""

    name: str
    workload: str


MAX_SERVICE_TIMEOUT = 1e9


def valid_name(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value) and value.strip() == value


def valid_timeout(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 < value <= MAX_SERVICE_TIMEOUT
    )


class ServiceClient:
    """One synchronous outbound call per agent generation."""

    def __init__(self, agent: "BaseAgent", replies: "MessageChannel"):
        self._agent = agent
        self._replies = replies
        self._lock = Lock()

    def call(
        self,
        service: str,
        capability: str,
        args: dict[str, Any],
        *,
        timeout: float,
        allow_side_effects: bool,
    ) -> Any:
        if not valid_name(service) or not valid_name(capability):
            raise CapabilityError("Service and capability names must be nonempty", 400)
        if not valid_timeout(timeout) or type(allow_side_effects) is not bool:
            raise CapabilityError("Invalid timeout or side-effect consent", 400)
        if not isinstance(args, dict) or any(not isinstance(key, str) for key in args):
            raise CapabilityError("Expected capability arguments by name", 400)
        try:
            arguments = json.dumps(args, allow_nan=False)
        except (TypeError, ValueError, RecursionError) as error:
            raise CapabilityError("Arguments must be JSON serializable", 400) from error
        if not self._lock.acquire(blocking=False):
            raise CapabilityError("This agent already has a Service call pending", 429)
        try:
            return self._exchange(
                service, capability, arguments, timeout, allow_side_effects
            )
        finally:
            self._lock.release()

    def _exchange(
        self,
        service: str,
        capability: str,
        arguments: str,
        timeout: float,
        consent: bool,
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
            allow_side_effects=consent,
        )
        try:
            self._agent.send_message(msg)
            while (remaining := deadline - time()) > 0:
                reply = self._replies.receive(timeout=remaining)
                if reply is None:
                    break
                data = reply.payload
                if data.get("request_id") != request_id:
                    continue
                if data["code"]:
                    raise CapabilityError(data["error"], data["code"])
                return data["data"]["result"]
        except (EOFError, OSError, ValueError) as error:
            raise CapabilityError("Service reply channel closed", 503) from error
        raise CapabilityError(f"Service '{service}' call timed out", 504)
