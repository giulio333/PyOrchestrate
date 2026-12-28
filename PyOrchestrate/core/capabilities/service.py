"""Names and agent-side transport for internal Services."""

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
import json
from threading import Lock, Thread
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
    from PyOrchestrate.core.utilities.messaging import MessageChannel


@dataclass(frozen=True)
class ServiceSpec:
    """Map a stable Service name to a workload in this orchestrator."""

    name: str
    workload: str


MAX_SERVICE_TIMEOUT = 1e9
_POLL_INTERVAL = 0.1
# Enough for the reader to see that the client is closed; covers one idle poll.
_CLOSE_JOIN = 0.5


def valid_name(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value) and value.strip() == value


def valid_timeout(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 < value <= MAX_SERVICE_TIMEOUT
    )


def _channel_closed() -> CapabilityError:
    return CapabilityError("Service reply channel closed", 503)


class ServiceClient:
    """Synchronous outbound calls of one agent generation, from any thread.

    A daemon thread, started by the first call, is the only reader of the reply
    queue. It hands each reply to the call waiting for that ``request_id`` and
    drops a reply nobody waits for any more. When the agent is asked to stop, or
    ends, the waiting calls fail at once with 503 and no other call is accepted.
    """

    def __init__(self, agent: "BaseAgent", replies: "MessageChannel"):
        self._agent = agent
        self._replies = replies
        # Guards the fields below: a call is registered or refused atomically,
        # so none can be left waiting without a reader.
        self._lock = Lock()
        self._waiting: dict[str, Future[Any]] = {}
        self._reader: Thread | None = None
        self._closed: Callable[[], CapabilityError] | None = None

    @property
    def _stopping(self) -> bool:
        return self._agent.control_events.stop_event.is_set()

    def close(self) -> None:
        """Fail the waiting calls, refuse the next ones and end the reader."""
        self._refuse_calls(AgentStoppingError)
        reader = self._reader
        if reader is not None:
            reader.join(timeout=_CLOSE_JOIN)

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
        return self._exchange(
            service, capability, arguments, timeout, allow_side_effects
        )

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
        reply = self._register(request_id)
        try:
            try:
                self._agent.send_message(msg)
            except (EOFError, OSError, ValueError) as error:
                raise _channel_closed() from error
            try:
                return reply.result(max(0.0, deadline - time()))
            except TimeoutError:
                if self._forget(request_id):
                    raise CapabilityError(
                        f"Service '{service}' call timed out", 504
                    ) from None
            # The reader took the call just before the deadline.
            return reply.result()
        finally:
            self._forget(request_id)

    def _register(self, request_id: str) -> "Future[Any]":
        with self._lock:
            if self._closed is not None:
                raise self._closed()
            if self._stopping:
                raise AgentStoppingError()
            if self._reader is None:
                reader = Thread(
                    target=self._read_replies,
                    name=f"{self._agent.name}-service-replies",
                    daemon=True,
                )
                reader.start()
                self._reader = reader
            reply: Future[Any] = Future()
            self._waiting[request_id] = reply
            return reply

    def _forget(self, request_id: str) -> bool:
        """Stop waiting for a reply; False when it has already been taken."""
        with self._lock:
            return self._waiting.pop(request_id, None) is not None

    def _read_replies(self) -> None:
        reason: Callable[[], CapabilityError] = _channel_closed
        try:
            while self._closed is None:
                if self._stopping:
                    reason = AgentStoppingError
                    return
                msg = self._replies.receive(timeout=_POLL_INTERVAL)
                if msg is not None:
                    self._deliver(msg.payload)
        except (EOFError, OSError, ValueError):
            self._agent.logger.debug(
                f"[{self._agent.name}] Service reply queue closed."
            )
        finally:
            self._refuse_calls(reason)

    def _deliver(self, payload: dict[str, Any]) -> None:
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
