"""Names and agent-side transport for internal Services."""

import asyncio
from collections.abc import Callable, Iterator
from concurrent.futures import Future, wait
from contextlib import contextmanager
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
from PyOrchestrate.core.messages import CallError, ServiceReply, ServiceRequest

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


def _checked_arguments(
    service: str, capability: str, args: dict[str, Any], timeout: float
) -> str:
    """Check what a call is made of, and return its arguments as JSON."""
    if not valid_name(service) or not valid_name(capability):
        raise CapabilityError("Service and capability names must be nonempty", 400)
    if not valid_timeout(timeout):
        raise CapabilityError("Invalid timeout", 400)
    if not isinstance(args, dict) or any(not isinstance(key, str) for key in args):
        raise CapabilityError("Expected capability arguments by name", 400)
    try:
        return json.dumps(args, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as error:
        raise CapabilityError("Arguments must be JSON serializable", 400) from error


@dataclass(frozen=True)
class _Call:
    """A call that was sent, with the reply it waits for."""

    request_id: str
    service: str
    deadline: float
    reply: "Future[Any]"

    @property
    def next_check(self) -> float:
        """The seconds to wait before looking again at whether to give up."""
        return min(_STOP_CHECK, max(0.0, self.deadline - time()))


def _error_told(told: CallError) -> CapabilityError:
    """Make the error of a reply.

    The orchestrator refuses the calls in line of an agent that it is about to stop,
    before the agent knows: it is the stop all the same.
    """
    if told.code == 503 and told.interrupted:
        return AgentStoppingError()
    return received_error(told)


def _line_closed() -> CapabilityError:
    return CapabilityError("The line with the orchestrator is closed", 503)


class ServiceClient:
    """Outbound calls of one agent generation, from any thread or event loop.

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
        """Make a call, and block the thread until its reply."""
        with self._sent(service, capability, args, timeout) as call:
            while self._still_waits(call):
                wait([call.reply], call.next_check)
            return call.reply.result()

    async def call_async(
        self,
        service: str,
        capability: str,
        args: dict[str, Any],
        *,
        timeout: float,
    ) -> Any:
        """Make a call, and leave the event loop free until its reply."""
        with self._sent(service, capability, args, timeout) as call:
            reply = asyncio.wrap_future(call.reply)
            while self._still_waits(call):
                await asyncio.wait([reply], timeout=call.next_check)
            # Not `await reply`: cancelled there, it would refuse the one arriving.
            await asyncio.wait([reply])
            return reply.result()

    @contextmanager
    def _sent(
        self, service: str, capability: str, args: dict[str, Any], timeout: float
    ) -> Iterator["_Call"]:
        """Send a call, and forget it at the end, however it goes."""
        arguments = _checked_arguments(service, capability, args, timeout)
        request_id = uuid4().hex
        deadline = time() + timeout
        call = _Call(request_id, service, deadline, self._register(request_id))
        try:
            self._agent.send_message(
                ServiceRequest(request_id, service, capability, arguments, deadline)
            )
            yield call
        finally:
            self._forget(request_id)

    def _still_waits(self, call: "_Call") -> bool:
        """Tell whether the reply is still to come.

        Raises:
            CapabilityError: If there is no more reason to wait for it.
        """
        if call.reply.done():
            return False
        error = self._reason_to_give_up(call.service, call.deadline)
        if error is not None and self._forget(call.request_id):
            raise error
        return error is None  # Otherwise the reply was taken just before.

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

    def _receive(self, reply: ServiceReply | None) -> None:
        """Hand a reply to the call that waits for it; None means no others come."""
        if reply is None:
            self._refuse_calls(AgentStoppingError if self._stopping else _line_closed)
            return
        with self._lock:
            waiting = self._waiting.pop(reply.request_id, None)
        if waiting is None:
            return
        if reply.error is None:
            waiting.set_result(reply.result)
        else:
            waiting.set_exception(_error_told(reply.error))

    def _refuse_calls(self, reason: Callable[[], CapabilityError]) -> None:
        """Fail the waiting calls and refuse the next ones."""
        with self._lock:
            if self._closed is None:
                self._closed = reason
            waiting = list(self._waiting.values())
            self._waiting.clear()
        for reply in waiting:
            reply.set_exception(reason())
