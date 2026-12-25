"""Orchestrator side of capabilities: send a request, wait for its answer."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import Counter
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.capabilities import (
    CapabilityError,
    CapabilitySpec,
    capability_request,
)
from PyOrchestrate.core.capabilities.service import (
    ServiceSpec,
    valid_name,
    MAX_SERVICE_TIMEOUT,
)
from PyOrchestrate.core.orchestrator.call_ledger import (
    Caller,
    CallLedger,
    Calls,
    Connection,
    Refusals,
    client_name,
)
from PyOrchestrate.core.orchestrator.memory import AgentLifecycleState, AgentEntry
from PyOrchestrate.core.utilities.messaging import ServiceMessage

if TYPE_CHECKING:
    from loguru import Logger

    from PyOrchestrate.core.orchestrator.event_store import EventStore
    from PyOrchestrate.core.orchestrator.memory import OMemory
    from PyOrchestrate.core.utilities.messaging import MessageChannel

__all__ = ["CapabilityBroker", "Traffic"]


@dataclass(frozen=True)
class Traffic:
    """The calls of the agents, the Routes and the clients, read at one moment."""

    calls: dict[Connection, Calls]
    running: dict[Connection, int]
    """How many calls still wait for their answer, for the connections with some."""
    refusals: dict[tuple[Caller, str], Refusals]
    """By caller and Service."""


@dataclass(frozen=True)
class _ServiceReply:
    caller: AttemptKey
    channel: MessageChannel
    request_id: str
    deadline: float

    def send(self, result: Any = None, error: CapabilityError | None = None) -> None:
        if time.time() >= self.deadline:
            return
        response = ServiceMessage.create_command_response(
            "orchestrator",
            "error" if error else "success",
            code=error.code if error else 0,
            error=str(error) if error else None,
            data={"result": result},
            request_id=self.request_id,
        )
        try:
            self.channel.send("", response)
        except Exception:
            # The caller generation has already retired, or its queue is broken:
            # nobody to tell, and the calls of the others must go on.
            pass


@dataclass(frozen=True)
class _QueuedCall:
    """A Service call of an agent, waiting for a free replica."""

    service: str
    capability: str
    args: dict[str, Any]
    allow_side_effects: bool
    reply: _ServiceReply
    caller: Caller | None


@dataclass
class _PendingCall:
    """One request sent to an agent and not answered yet."""

    agent_name: str
    key: AttemptKey
    service_reply: _ServiceReply | None = None
    deadline: float = float("inf")
    connection: Connection | None = None
    """None when nobody said who calls."""
    done: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: CapabilityError | None = None

    def finish(self, result: Any = None, error: CapabilityError | None = None) -> None:
        if self.service_reply is not None:
            self.service_reply.send(result, error)
            return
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

    A Service call of an agent that finds every replica busy waits its turn.
    `advance_services`, called by the router after every read, hands it to the
    first replica that is free. `invoke_service` never waits for a replica.

    Every `invoke` is recorded in the `EventStore`, errors included. Service calls
    are not, as they would push the other events out: `traffic` tells how many there
    were, with those of the callers that said who they are.
    """

    def __init__(
        self,
        memory: OMemory,
        event_store: EventStore,
        logger: Logger,
        max_pending: int = 4,
        service_max_pending: int = 16,
    ) -> None:
        """Create a broker with no agent ready and no call pending.

        Args:
            memory: Registry of the agent entries.
            event_store: Where each call is recorded.
            logger: Orchestrator logger.
            max_pending: Calls one agent may have waiting for an answer at
                once; beyond it `invoke` answers 429. A call answered 504
                stops counting, even if the agent is still running it.
            service_max_pending: Service calls one agent may have in progress
                or waiting at once; beyond it `route_service` answers 429.
        """
        self.memory = memory
        self.event_store = event_store
        self.logger = logger
        self.max_pending = max_pending
        self.service_max_pending = service_max_pending
        # One lock for readiness, the pending calls and the closed flag: a
        # call is registered and a termination fails calls atomically, so no
        # call can be registered for an agent that has just ended.
        self._lock = threading.Lock()
        self._ready: dict[str, AttemptKey] = {}
        self._stopping: set[AttemptKey] = set()
        self._pending: dict[str, _PendingCall] = {}
        # A caller deadline can end the wait while the replica is still busy.
        self._executing: dict[str, AttemptKey] = {}
        # Service calls of the agents that found every replica busy, oldest first.
        self._queued: list[_QueuedCall] = []
        self._services: dict[str, ServiceSpec] = {}
        self._ledger = CallLedger()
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
        client: str | None = None,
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
            client: Which client of the command interface calls, for `traffic`.
                None leaves the call out of it.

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
            caller = None if client is None else Caller("client", client_name(client))
            result = self._call(agent_name, spec, args, timeout, started_at, caller)
            outcome = "ok"
            return result
        except CapabilityError as error:
            outcome = str(error.code)
            raise
        finally:
            self._audit(agent_name, capability, spec, args, outcome, started)

    def apply_service(self, spec: ServiceSpec) -> ServiceSpec:
        if not isinstance(spec, ServiceSpec) or not (
            valid_name(spec.name) and valid_name(spec.workload)
        ):
            raise ValueError("Expected a ServiceSpec with a valid name and workload")
        with self._lock:
            if self._closed:
                raise RuntimeError("Service registration is closed")
            self._services[spec.name] = spec
        return spec

    def services(self) -> dict[str, ServiceSpec]:
        """Return the registered Services by name."""
        with self._lock:
            return dict(self._services)

    def remove_service(self, name: str) -> None:
        with self._lock:
            del self._services[name]

    def traffic(self) -> Traffic:
        """Return what was called since the orchestrator started, and by whom."""
        with self._lock:
            running = Counter(
                call.connection
                for call in self._pending.values()
                if call.connection is not None
            )
            return Traffic(self._ledger.calls(), dict(running), self._ledger.refusals())

    def _refuse_unlocked(self, caller: Caller | None, service: Any, code: int) -> None:
        """Count a Service call that will not reach a replica."""
        if caller is not None and valid_name(service) and not self._closed:
            self._ledger.refused(caller, service, code, time.time())

    def route_service(
        self, sender: str, key: AttemptKey, payload: dict[str, Any]
    ) -> None:
        """Send an agent request to a replica or put it in line, without blocking."""
        with self._lock:
            entry = self.memory.get_agent(sender)
            if (
                entry is None
                or entry.current_attempt_key != key
                or entry.service_replies is None
            ):
                return
            request_id = payload.get("request_id")
            if not isinstance(request_id, str) or not request_id:
                return
            deadline = payload.get("deadline")
            now = time.time()
            if (
                not isinstance(deadline, (int, float))
                or isinstance(deadline, bool)
                or not deadline <= now + MAX_SERVICE_TIMEOUT
            ):
                reply = _ServiceReply(key, entry.service_replies, request_id, now + 1)
                reply.send(error=CapabilityError("Invalid Service deadline", 400))
                return
            workload = entry.workload_name
            caller = None if workload is None else Caller("workload", workload)
            if deadline <= now:
                self._refuse_unlocked(caller, payload.get("service"), 504)
                return
            reply = _ServiceReply(key, entry.service_replies, request_id, deadline)
            try:
                self._admit_service(payload, reply, now, caller)
            except CapabilityError as error:
                self._refuse_unlocked(caller, payload.get("service"), error.code)
                reply.send(error=error)

    def _admit_service(
        self,
        payload: dict[str, Any],
        reply: _ServiceReply,
        now: float,
        caller: Caller | None,
    ) -> None:
        if self._closed:
            raise CapabilityError("orchestrator is shutting down", 503)
        service, capability = payload.get("service"), payload.get("capability")
        consent, arguments = payload.get("allow_side_effects"), payload.get("arguments")
        if not (
            valid_name(service)
            and valid_name(capability)
            and isinstance(consent, bool)
            and isinstance(arguments, str)
        ):
            raise CapabilityError("Invalid Service request", 400)
        try:
            args = json.loads(arguments)
        except (ValueError, RecursionError) as error:
            raise CapabilityError("Invalid Service arguments", 400) from error
        if not isinstance(args, dict):
            raise CapabilityError("Expected capability arguments by name", 400)
        self._advance_services_unlocked(now)
        pending = sum(
            call.service_reply is not None and call.service_reply.caller == reply.caller
            for call in self._pending.values()
        ) + sum(call.reply.caller == reply.caller for call in self._queued)
        if pending >= self.service_max_pending:
            raise CapabilityError(
                f"This agent already has {pending} Service calls pending", 429
            )
        call = _QueuedCall(service, capability, args, consent, reply, caller)
        try:
            self._dispatch_queued_unlocked(call)
        except CapabilityError as error:
            if error.code != 429:
                raise
            self._queued.append(call)

    def _dispatch_queued_unlocked(self, call: _QueuedCall) -> None:
        self._dispatch_service_unlocked(
            call.service,
            call.capability,
            call.args,
            allow_side_effects=call.allow_side_effects,
            deadline=call.reply.deadline,
            service_reply=call.reply,
            caller=call.caller,
        )

    def invoke_service(
        self,
        service: str,
        capability: str,
        args: dict[str, Any],
        *,
        allow_side_effects: bool,
        deadline: float,
        route: str | None = None,
    ) -> Any:
        """Invoke a Service from a trusted adapter using an absolute deadline.

        ``route`` is the address of the Route that calls, for `traffic`; None leaves
        the call out of it.
        """
        if not (
            valid_name(service)
            and valid_name(capability)
            and isinstance(args, dict)
            and all(isinstance(name, str) for name in args)
            and type(allow_side_effects) is bool
            and type(deadline) in (int, float)
            and -float("inf") < deadline < float("inf")
        ):
            raise CapabilityError("Invalid Service request", 400)
        caller = None if route is None else Caller("route", route)
        with self._lock:
            try:
                request_id, call = self._dispatch_service_unlocked(
                    service,
                    capability,
                    args,
                    allow_side_effects=allow_side_effects,
                    deadline=deadline,
                    caller=caller,
                )
            except CapabilityError as error:
                self._refuse_unlocked(caller, service, error.code)
                raise
        return self._wait_for_result(request_id, call)

    def _dispatch_service_unlocked(
        self,
        service: str,
        capability: str,
        args: dict[str, Any],
        *,
        allow_side_effects: bool,
        deadline: float,
        service_reply: _ServiceReply | None = None,
        caller: Caller | None = None,
    ) -> tuple[str, _PendingCall]:
        if self._closed:
            raise CapabilityError("orchestrator is shutting down", 503)
        now = time.time()
        if now >= deadline:
            raise CapabilityError("Service call timed out before dispatch", 504)
        if service_reply is None:
            self._advance_services_unlocked(now)
        entry, key, channel, spec = self._select_service(
            service, capability, args, allow_side_effects
        )
        deadline = min(deadline, now + spec.timeout)
        if time.time() >= deadline:
            raise CapabilityError("Service call timed out before dispatch", 504)
        request_id = uuid.uuid4().hex
        call = _PendingCall(entry.name, key, service_reply, deadline)
        self._pending[request_id] = call
        self._executing[request_id] = key
        self._count_unlocked(call, caller, service, entry, capability)
        self._send_unlocked(channel, entry.name, request_id, spec, args, deadline)
        return request_id, call

    def _count_unlocked(
        self,
        call: _PendingCall,
        caller: Caller | None,
        service: str | None,
        entry: AgentEntry,
        capability: str,
    ) -> None:
        """Count a call that leaves for a replica, if it is known who makes it."""
        if caller is not None and entry.workload_name is not None:
            call.connection = Connection(
                caller, service, entry.workload_name, capability
            )
            self._ledger.sent(call.connection, time.time())

    def describe_service(
        self,
        service: str,
        capabilities: Iterable[str],
        side_effect_capabilities: Collection[str],
    ) -> list[CapabilitySpec]:
        """Return the declarations of the capabilities a caller could use now.

        They come from the ready replicas, busy ones included. Nothing is run, and
        `traffic` does not count it.

        Args:
            service: Name of the Service.
            capabilities: Names the caller may use.
            side_effect_capabilities: Those it may use even if they are declared
                with ``side_effects=True``.

        Returns:
            One declaration for each name that some ready replica would accept, in
            the order of ``capabilities``. The other names are left out.

        Raises:
            CapabilityError: 404 for an unknown Service, 409 when it has no ready
                replica, 503 when the orchestrator is shutting down.
        """
        with self._lock:
            if self._closed:
                raise CapabilityError("orchestrator is shutting down", 503)
            mapping = self._services.get(service)
            if mapping is None:
                raise CapabilityError(f"Unknown Service '{service}'", 404)
            replicas = [
                entry for entry, _ in self._ready_replicas_unlocked(mapping.workload)
            ]
        if not replicas:
            raise CapabilityError(f"Service '{service}' has no ready replica", 409)
        found = []
        for name in capabilities:
            # Replicas may run different versions: one that refuses the call must
            # not hide another that accepts it.
            for entry in replicas:
                spec = entry.capabilities.get(name)
                if spec is not None and (
                    not spec.side_effects or name in side_effect_capabilities
                ):
                    found.append(spec)
                    break
        return found

    def _ready_replicas_unlocked(
        self, workload: str
    ) -> Iterator[tuple[AgentEntry, AttemptKey]]:
        """Yield the replicas that can take calls, by name, with their attempt."""
        for entry in sorted(self.memory.agents, key=lambda entry: entry.name):
            key = self._ready.get(entry.name)
            if (
                entry.workload_name == workload
                and key is not None
                and entry.current_attempt_key == key
                and entry.state is AgentLifecycleState.RUNNING
            ):
                yield entry, key

    def _select_service(
        self, service: str, capability: str, args: dict[str, Any], consent: bool
    ) -> tuple[AgentEntry, AttemptKey, MessageChannel, CapabilitySpec]:
        mapping = self._services.get(service)
        if mapping is None:
            raise CapabilityError(f"Unknown Service '{service}'", 404)
        saturated = False
        incompatible = None
        for entry, key in self._ready_replicas_unlocked(mapping.workload):
            try:
                spec = self._check_entry(entry, capability, args, consent)
            except CapabilityError as error:
                incompatible = error
                continue
            channel = entry.capability_channel
            if channel is None or entry.current_attempt_key != key:
                continue
            if (
                key in self._executing.values()
                or self._waiting(key) >= self.max_pending
            ):
                saturated = True
                continue
            return entry, key, channel, spec
        if saturated:
            raise CapabilityError(f"Service '{service}' has no free replica", 429)
        if incompatible is not None:
            raise incompatible
        raise CapabilityError(f"Service '{service}' has no ready replica", 409)

    def advance_services(self) -> None:
        """Expire the Service calls out of time and serve the waiting ones."""
        with self._lock:
            self._advance_services_unlocked(time.time())

    def _advance_services_unlocked(self, now: float) -> None:
        expired = [
            request_id
            for request_id, call in self._pending.items()
            if call.service_reply is not None and call.deadline <= now
        ]
        self._fail_unlocked(expired, "Service call timed out", 504)
        # Every replica is busy, or none is ready, for these: once is enough.
        unavailable: set[tuple[str, str]] = set()
        waiting = []
        for call in self._queued:
            if call.reply.deadline <= now:
                # The caller has given up and raised the error on its own side.
                self._refuse_unlocked(call.caller, call.service, 504)
                continue
            if call.reply.caller in self._stopping:
                # It may still wait for the answer, in `on_stop()`.
                self._refuse_unlocked(call.caller, call.service, 503)
                error = CapabilityError("The calling agent is stopping", 503)
                call.reply.send(error=error)
                continue
            target = (call.service, call.capability)
            if target not in unavailable:
                try:
                    self._dispatch_queued_unlocked(call)
                    continue
                except CapabilityError as error:
                    if error.code not in (409, 429):
                        self._refuse_unlocked(call.caller, call.service, error.code)
                        call.reply.send(error=error)
                        continue
                    unavailable.add(target)
            waiting.append(call)
        self._queued = waiting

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
        """Forget readiness and the calls to and from the exact attempt."""
        with self._lock:
            self._stopping.discard(key)
            self._withdraw_readiness(agent_name, key)
            ended = [
                request_id
                for request_id, call in self._pending.items()
                if call.key == key
            ]
            self._fail_unlocked(ended, "agent terminated during the call", 502)
            for request_id, attempt in list(self._executing.items()):
                if attempt == key:
                    del self._executing[request_id]
            for request_id, call in list(self._pending.items()):
                if call.service_reply is not None and call.service_reply.caller == key:
                    del self._pending[request_id]
            for queued in self._queued:
                if queued.reply.caller == key:
                    self._refuse_unlocked(queued.caller, queued.service, 503)
            self._queued = [call for call in self._queued if call.reply.caller != key]

    def resolve(self, agent_name: str, payload: dict[str, Any]) -> None:
        """Hand an agent's answer to the call waiting for it.

        An answer for an unknown or expired call is dropped.

        Args:
            agent_name: Name of the agent that answered.
            payload: The ``capability_result`` payload.
        """
        request_id = str(payload.get("request_id"))
        key = payload.get("attempt_key")
        with self._lock:
            if key is not None and self._executing.get(request_id) == key:
                del self._executing[request_id]
            call = self._pending.get(request_id)
            if call is None or call.agent_name != agent_name or call.key != key:
                return
            del self._pending[request_id]
            if payload.get("expired") or time.time() >= call.deadline:
                call.finish(error=CapabilityError("Capability call timed out", 504))
            elif payload.get("ok") is True:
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
            self._executing.clear()
            self._stopping.clear()
            self._fail_unlocked(
                list(self._pending), "orchestrator is shutting down", 503
            )
        for entry in self.memory.agents:
            for channel in (entry.capability_channel, entry.service_replies):
                if channel is None:
                    continue
                try:
                    channel.discard()
                except Exception as error:
                    self.logger.error(
                        f"Failed to discard a capability queue of '{entry.name}': {error}"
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
        return self._check_entry(entry, capability, args, allow_side_effects)

    def _check_entry(
        self,
        entry: AgentEntry,
        capability: str,
        args: dict[str, Any],
        allow_side_effects: bool,
    ) -> CapabilitySpec:
        spec = entry.capabilities.get(capability)
        if spec is None:
            raise CapabilityError(
                f"Agent '{entry.name}' has no capability '{capability}'", 404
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
        caller: Caller | None,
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
        with self._lock:
            call, channel, entry = self._register(agent_name, request_id, deadline)
            self._count_unlocked(call, caller, None, entry, spec.name)
            self._send_unlocked(channel, agent_name, request_id, spec, args, deadline)
        return self._wait_for_result(
            request_id,
            call,
            timeout_message=(
                f"Capability '{spec.name}' of '{agent_name}' timed out after {limit:g} s"
            ),
        )

    def _wait_for_result(
        self,
        request_id: str,
        call: _PendingCall,
        *,
        timeout_message: str = "Service call timed out",
    ) -> Any:
        if not call.done.wait(max(0.0, call.deadline - time.time())):
            with self._lock:
                expired = self._pending.pop(request_id, None)
            if expired is not None:
                raise CapabilityError(timeout_message, 504)
            # resolve() won the race against the deadline.
            call.done.wait()
        if call.error is not None:
            raise call.error
        return call.result

    def _send_unlocked(self, channel, agent_name, request_id, spec, args, deadline):
        try:
            channel.send(
                agent_name,
                capability_request(
                    request_id, spec.name, args, deadline, acknowledge_expiry=True
                ),
            )
        except Exception as error:
            self._executing.pop(request_id, None)
            self._fail_unlocked([request_id], f"agent queue closed: {error}", 502)

    def _waiting(self, key: AttemptKey) -> int:
        return sum(call.key == key for call in self._pending.values())

    def _register(
        self, agent_name: str, request_id: str, deadline: float
    ) -> tuple[_PendingCall, MessageChannel, AgentEntry]:
        """Register a direct call under the broker lock."""
        if self._closed:
            raise CapabilityError("orchestrator is shutting down", 503)
        entry = self.memory.get_agent(agent_name)
        key = self._ready.get(agent_name)
        channel = entry.capability_channel if entry is not None else None
        if (
            entry is None
            or key is None
            or channel is None
            or entry.state is not AgentLifecycleState.RUNNING
            or entry.current_attempt_key != key
        ):
            raise CapabilityError(
                f"Agent '{agent_name}' is not running or not ready", 409
            )
        waiting = self._waiting(key)
        if waiting >= self.max_pending:
            raise CapabilityError(
                f"Agent '{agent_name}' already has {waiting} calls waiting", 429
            )
        call = _PendingCall(agent_name, key, deadline=deadline)
        self._pending[request_id] = call
        self._executing[request_id] = key
        return call, channel, entry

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
