"""Orchestrator side of capabilities: send a request, wait for its answer."""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.capabilities import (
    CapabilityError,
    CapabilitySpec,
    capability_request,
)
from PyOrchestrate.core.orchestrator.memory import AgentLifecycleState

if TYPE_CHECKING:
    from loguru import Logger

    from PyOrchestrate.core.orchestrator.event_store import EventStore
    from PyOrchestrate.core.orchestrator.memory import OMemory
    from PyOrchestrate.core.utilities.messaging import MessageChannel

__all__ = ["CapabilityBroker"]


@dataclass
class _PendingCall:
    """One request sent to an agent and not answered yet."""

    agent_name: str
    key: AttemptKey
    done: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: CapabilityError | None = None

    def finish(self, result: Any = None, error: CapabilityError | None = None) -> None:
        self.result = result
        self.error = error
        self.done.set()


class CapabilityBroker:
    """Send capability calls to agents and match their answers.

    `invoke` checks the call, puts a request on the agent's queue and blocks
    until the answer, the deadline, the end of the agent or `close`. The
    answers are handed over by `MessageRouter`, already filtered by
    generation, through `resolve`; readiness and termination come from it as
    well, through `agent_ready` and `agent_terminated`.

    Every `invoke` is recorded in the `EventStore`, errors included.
    """

    def __init__(
        self,
        memory: OMemory,
        event_store: EventStore,
        logger: Logger,
        max_pending: int = 4,
    ) -> None:
        """Create a broker with no agent ready and no call pending.

        Args:
            memory: Registry of the agent entries.
            event_store: Where each call is recorded.
            logger: Orchestrator logger.
            max_pending: Calls one agent may have waiting for an answer at
                once; beyond it `invoke` answers 429. A call answered 504
                stops counting, even if the agent is still running it.
        """
        self.memory = memory
        self.event_store = event_store
        self.logger = logger
        self.max_pending = max_pending
        # One lock for readiness, the pending calls and the closed flag: a
        # call is registered and a termination fails calls atomically, so no
        # call can be registered for an agent that has just ended.
        self._lock = threading.Lock()
        self._ready: dict[str, AttemptKey] = {}
        self._stopping: set[AttemptKey] = set()
        self._pending: dict[str, _PendingCall] = {}
        self._closed = False

    def invoke(
        self,
        agent_name: str,
        capability: str,
        args: dict[str, Any],
        *,
        allow_side_effects: bool,
        timeout: float | None = None,
        started_at: float | None = None,
    ) -> Any:
        """Call a capability of an agent and wait for its result.

        Args:
            agent_name: Name of the registered agent.
            capability: Name of the capability.
            args: Arguments by name, as decoded from JSON.
            allow_side_effects: Whether the caller may run a capability
                declared with ``side_effects=True``.
            timeout: The caller's budget in seconds; capped by, and
                defaulting to, the capability's own timeout.
            started_at: ``time.time()`` when the request reached the
                orchestrator; the budget is counted from it. None counts it
                from now. A call whose deadline has already passed is answered
                504 without being sent to the agent.

        Returns:
            The capability's result, JSON-ready.

        Raises:
            CapabilityError: 404 for an unknown agent or capability, 403 for a
                side effect not allowed, 400 for arguments out of schema, 409
                when the agent is not running and ready, 429 when it has too
                many calls waiting, 500 when the method raised, 502 when the
                agent ended during the call, 503 when the orchestrator is
                shutting down, 504 when the deadline passed.
        """
        started = time.monotonic()
        spec: CapabilitySpec | None = None
        outcome = "error"
        try:
            spec = self._check(agent_name, capability, args, allow_side_effects)
            result = self._call(agent_name, spec, args, timeout, started_at)
            outcome = "ok"
            return result
        except CapabilityError as error:
            outcome = str(error.code)
            raise
        finally:
            self._audit(agent_name, capability, spec, args, outcome, started)

    def is_ready(self, agent_name: str) -> bool:
        """Tell whether the agent's current generation can take calls.

        Args:
            agent_name: Name of the agent.

        Returns:
            True when the generation that reported ready is the entry's
            current one and the entry is running.
        """
        entry = self.memory.get_agent(agent_name)
        if entry is None:
            return False
        with self._lock:
            if agent_name not in self._ready:
                return False
            ready_generation = self._ready[agent_name]
        return (
            ready_generation == entry.current_attempt_key
            and entry.state is AgentLifecycleState.RUNNING
        )

    def agent_ready(self, agent_name: str, key: AttemptKey) -> bool:
        """Record readiness only for the current attempt while it accepts work."""
        with self._lock:
            entry = self.memory.get_agent(agent_name)
            if (
                self._closed
                or key in self._stopping
                or entry is None
                or entry.current_attempt_key != key
                or entry.state
                not in {AgentLifecycleState.STARTING, AgentLifecycleState.RUNNING}
            ):
                return False
            self._ready[agent_name] = key
            return True

    def agent_stopping(self, agent_name: str, key: AttemptKey) -> None:
        """Withdraw readiness while still accepting replies to admitted calls."""
        with self._lock:
            entry = self.memory.get_agent(agent_name)
            if (
                not self._closed
                and entry is not None
                and entry.current_attempt_key == key
                and entry.state
                not in {AgentLifecycleState.TERMINATED, AgentLifecycleState.FAILED}
            ):
                self._stopping.add(key)
            self._withdraw_readiness(agent_name, key)

    def _withdraw_readiness(self, agent_name: str, key: AttemptKey) -> None:
        if self._ready.get(agent_name) == key:
            del self._ready[agent_name]

    def agent_terminated(self, agent_name: str, key: AttemptKey) -> None:
        """Forget readiness and fail pending calls for the exact attempt."""
        with self._lock:
            self._stopping.discard(key)
            self._withdraw_readiness(agent_name, key)
            ended = [
                request_id
                for request_id, call in self._pending.items()
                if call.key == key
            ]
            self._fail_unlocked(ended, "agent terminated during the call", 502)

    def resolve(self, agent_name: str, payload: dict[str, Any]) -> None:
        """Hand an agent's answer to the call waiting for it.

        An answer for an unknown or expired call is dropped.

        Args:
            agent_name: Name of the agent that answered.
            payload: The ``capability_result`` payload.
        """
        request_id = str(payload.get("request_id"))
        with self._lock:
            call = self._pending.get(request_id)
            if (
                call is None
                or call.agent_name != agent_name
                or call.key != payload.get("attempt_key")
            ):
                self.logger.debug(
                    f"Dropped capability answer {request_id} from '{agent_name}': "
                    "no call is waiting for it."
                )
                return
            del self._pending[request_id]
        # Key on `ok`: a success reply also carries an empty `error`.
        if payload.get("ok") is True:
            call.finish(result=payload.get("result"))
        else:
            message = f"{payload.get('error_type')}: {payload.get('error')}"
            call.finish(error=CapabilityError(message, 500))

    def close(self) -> None:
        """Fail every waiting call with 503 and refuse the next ones.

        Also discards the current request queue of every agent: the broker is
        its writer, and an unread request left in a process queue could hold
        the interpreter at exit. Call it once the agents are stopped.
        """
        with self._lock:
            self._closed = True
            self._ready.clear()
            self._stopping.clear()
            self._fail_unlocked(
                list(self._pending), "orchestrator is shutting down", 503
            )
        for entry in self.memory.agents:
            channel = entry.capability_channel
            if channel is None:
                continue
            try:
                channel.discard()
            except Exception as error:
                self.logger.error(
                    f"Failed to discard the capability queue of '{entry.name}': "
                    f"{error}"
                )

    def _check(
        self,
        agent_name: str,
        capability: str,
        args: dict[str, Any],
        allow_side_effects: bool,
    ) -> CapabilitySpec:
        """Run the checks that need no agent: 503, 404, 403, 400."""
        if self._closed:
            raise CapabilityError("orchestrator is shutting down", 503)
        entry = self.memory.get_agent(agent_name)
        if entry is None:
            raise CapabilityError(f"Unknown agent '{agent_name}'", 404)
        spec = entry.capabilities.get(capability)
        if spec is None:
            raise CapabilityError(
                f"Agent '{agent_name}' has no capability '{capability}'", 404
            )
        if spec.side_effects and not allow_side_effects:
            raise CapabilityError(
                f"Capability '{capability}' has side effects and the caller "
                "is not allowed to run them",
                403,
            )
        spec.check_arguments(args)
        return spec

    def _call(
        self,
        agent_name: str,
        spec: CapabilitySpec,
        args: dict[str, Any],
        timeout: float | None,
        started_at: float | None,
    ) -> Any:
        """Queue the request, then wait for its outcome: 409, 429 and later."""
        limit = min(timeout or spec.timeout, spec.timeout)
        deadline = (started_at if started_at is not None else time.time()) + limit
        if time.time() >= deadline:
            # It waited for a worker longer than the caller's budget: the
            # caller has given up, so the call must not start now.
            raise CapabilityError(
                f"Capability '{spec.name}' of '{agent_name}' timed out after "
                f"{limit:g} s before it was sent to the agent",
                504,
            )
        request_id = uuid.uuid4().hex
        call, channel = self._register(agent_name, request_id)
        try:
            channel.send(
                agent_name, capability_request(request_id, spec.name, args, deadline)
            )
        except (OSError, ValueError) as error:
            # The queue was discarded by a new generation in the meantime.
            with self._lock:
                self._fail_unlocked([request_id], f"agent queue closed: {error}", 502)
        if not call.done.wait(max(0.0, deadline - time.time())):
            with self._lock:
                expired = self._pending.pop(request_id, None)
            if expired is not None:
                raise CapabilityError(
                    f"Capability '{spec.name}' of '{agent_name}' timed out "
                    f"after {limit:g} s",
                    504,
                )
            # resolve() won the race against the deadline.
            call.done.wait()
        if call.error is not None:
            raise call.error
        return call.result

    def _register(
        self, agent_name: str, request_id: str
    ) -> tuple[_PendingCall, MessageChannel]:
        """Check readiness and the cap, and register the call, atomically."""
        entry = self.memory.get_agent(agent_name)
        assert entry is not None
        key = entry.current_attempt_key
        channel = entry.capability_channel
        with self._lock:
            if self._closed:
                raise CapabilityError("orchestrator is shutting down", 503)
            ready = (
                key is not None
                and self._ready.get(agent_name) == key
                and entry.state is AgentLifecycleState.RUNNING
                # Re-read: a restart between the two reads above changed both.
                and entry.current_attempt_key == key
            )
            if not ready or channel is None or key is None:
                raise CapabilityError(
                    f"Agent '{agent_name}' is not running or not ready", 409
                )
            waiting = sum(1 for call in self._pending.values() if call.key == key)
            if waiting >= self.max_pending:
                raise CapabilityError(
                    f"Agent '{agent_name}' already has {waiting} calls waiting", 429
                )
            call = _PendingCall(agent_name, key)
            self._pending[request_id] = call
        return call, channel

    def _fail_unlocked(self, request_ids: list[str], message: str, code: int) -> None:
        """Fail the given calls; the caller holds the lock."""
        for request_id in request_ids:
            call = self._pending.pop(request_id, None)
            if call is not None:
                call.finish(error=CapabilityError(message, code))

    def _audit(
        self,
        agent_name: str,
        capability: str,
        spec: CapabilitySpec | None,
        args: dict[str, Any],
        outcome: str,
        started: float,
    ) -> None:
        """Record one `invoke` in the event store; the result is not kept."""
        try:
            encoded_args = json.dumps(args, default=str)
        except (TypeError, ValueError):
            encoded_args = repr(args)
        self.event_store.record(
            category="capability",
            event_name="CAPABILITY_INVOKED",
            agent=agent_name,
            severity="INFO" if outcome == "ok" else "ERROR",
            data={
                "capability": capability,
                "side_effects": str(spec.side_effects if spec else False),
                "outcome": outcome,
                "duration_ms": str(round((time.monotonic() - started) * 1000)),
                "args": encoded_args,
            },
        )
