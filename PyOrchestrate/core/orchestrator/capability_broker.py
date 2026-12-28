"""Orchestrator side of capabilities: send a request, wait for its answer."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import Counter
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.capabilities import (
    CapabilityError,
    CapabilitySpec,
    capability_request,
)
from PyOrchestrate.core.capabilities.errors import received_error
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
)
from PyOrchestrate.core.orchestrator.event_store import EventStore
from PyOrchestrate.core.orchestrator.memory import AgentLifecycleState, AgentEntry
from PyOrchestrate.core.orchestrator.service_call import (
    AgentReply,
    Outcome,
    Reply,
    ServiceCall,
    WaitingReply,
    call_event,
)

if TYPE_CHECKING:
    from loguru import Logger

    from PyOrchestrate.core.orchestrator.memory import OMemory
    from PyOrchestrate.core.utilities.messaging import MessageChannel

__all__ = ["CapabilityBroker", "Replica", "Traffic"]

_SHUTTING_DOWN = "orchestrator is shutting down"


def _shutting_down() -> CapabilityError:
    error = CapabilityError(_SHUTTING_DOWN, 503)
    error.interrupted = True
    return error


def _caller_ended(asked: bool) -> CapabilityError:
    """Return how a call ended without its caller, which may have been asked to stop."""
    error = CapabilityError("The calling agent ended before the answer", 503)
    error.interrupted = asked
    return error


@dataclass(frozen=True)
class Traffic:
    """The calls of the agents, the Routes and the clients, read at one moment."""

    calls: dict[Connection, Calls]
    running: dict[Connection, int]
    """How many calls still wait for their answer, for the connections with some."""
    refusals: dict[tuple[Caller, str], Refusals]
    """By caller and Service."""


@dataclass(frozen=True)
class Replica:
    """An agent that serves the calls to its workload."""

    entry: AgentEntry
    ready: bool
    busy: bool
    """Whether it is running a call: it takes the next one after that."""


@dataclass
class _PendingCall:
    """One request sent to an agent and not answered yet."""

    agent_name: str
    key: AttemptKey
    call: ServiceCall
    deadline: float
    side_effects: bool
    connection: Connection | None = None
    """None when nobody said who calls."""


@dataclass(frozen=True)
class _WaitingCall:
    """A Service call in line for a busy replica."""

    call: ServiceCall
    until: float
    """When it leaves the line, as ``time.time()``."""
    replica_key: AttemptKey | None
    """The attempt of the exact replica it asked for: the next one is another."""


class CapabilityBroker:
    """Send the calls of the Services to the replicas and match their answers.

    `submit` takes a call from whoever makes it, together with where to answer: an
    agent, a client of the command interface or a Route. It chooses the replica, and
    a replica runs one call at a time. A call that finds every replica busy waits its
    turn, unless it asked not to: `advance_services`, called by the router after every
    read, hands it to the first replica that is free, or to the exact one it named.
    `invoke_service` is for a caller that blocks, and never waits for a replica.

    The answers of the agents are handed over by `MessageRouter`, already filtered
    by generation, through `resolve`; readiness and termination come from it as
    well, through `agent_ready` and `agent_terminated`.

    `traffic` tells how many calls there were, with those of the callers that said
    who they are. Every call is also an event of the history, once it is over.
    """

    def __init__(
        self,
        memory: OMemory,
        logger: Logger,
        service_max_pending: int = 16,
        history: EventStore | None = None,
    ) -> None:
        """Create a broker with no agent ready and no call pending.

        Args:
            memory: Registry of the agent entries.
            logger: Orchestrator logger.
            service_max_pending: Service calls one agent, or another owner of
                calls, may have in progress or waiting at once; beyond it the
                answer is 429.
            history: Where each call is recorded; None records none.
        """
        self.memory = memory
        self.logger = logger
        self.service_max_pending = service_max_pending
        self._history = history
        # One lock for readiness, the pending calls and the closed flag: a
        # call is registered and a termination fails calls atomically, so no
        # call can be registered for an agent that has just ended.
        self._lock = threading.Lock()
        self._ready: dict[str, AttemptKey] = {}
        self._stopping: set[AttemptKey] = set()
        # Those of them that somebody asked to stop: they do not end by themselves.
        self._asked_to_stop: set[AttemptKey] = set()
        self._pending: dict[str, _PendingCall] = {}
        # A caller deadline can end the wait while the replica is still busy.
        self._executing: dict[str, AttemptKey] = {}
        # Service calls that found every replica busy, oldest first.
        self._queued: list[_WaitingCall] = []
        self._services: dict[str, ServiceSpec] = {}
        self._ledger = CallLedger()
        self._closed = False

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

    def _record(self, call: ServiceCall, outcome: Outcome) -> None:
        """Write a call that is over in the history, which only keeps it in memory."""
        if self._history is None:
            return
        seconds = time.monotonic() - call.started
        try:
            self._history.record(
                **call_event(
                    call.service,
                    call.capability,
                    call.source,
                    call.caller,
                    outcome,
                    seconds,
                    call.shown_args,
                )
            )
        except Exception as error:
            self.logger.error(f"Failed to record a capability call: {error}")

    def _deliver(self, call: ServiceCall, outcome: Outcome) -> None:
        """Record an outcome and hand it over.

        One that cannot be must not stop the other calls.
        """
        self._record(call, outcome)
        self._answer(call.reply, outcome)

    def _answer(self, reply: Reply, outcome: Outcome) -> None:
        try:
            reply.send(outcome)
        except Exception as error:
            self.logger.error(f"Failed to answer a capability call: {error}")

    def _finish(
        self,
        call: _PendingCall,
        result: Any = None,
        error: CapabilityError | None = None,
    ) -> None:
        """Count how a call that left for a replica ended, and answer it."""
        if error is not None and call.connection is not None:
            self._ledger.ended(call.connection, error, time.time())
        self._deliver(
            call.call, Outcome(result, error, call.agent_name, call.side_effects)
        )

    def _lost(self, call: _PendingCall, message: str, code: int) -> CapabilityError:
        """Return the error of a call that its replica did not answer."""
        error = CapabilityError(message, code)
        error.interrupted = self._closed or not self._asked_to_stop.isdisjoint(
            (call.key, call.call.owner)
        )
        return error

    def _expire_unlocked(self, request_id: str) -> None:
        call = self._pending.pop(request_id)
        self._finish(call, error=self._lost(call, "Service call timed out", 504))

    def _reject_unlocked(self, call: ServiceCall, error: CapabilityError) -> None:
        """Count and answer a Service call that will not reach a replica."""
        self._refuse_unlocked(call.caller, call.service, error.code)
        effects = self._has_side_effects(call)
        self._deliver(call, Outcome(error=error, side_effects=effects))

    def _has_side_effects(self, call: ServiceCall) -> bool | None:
        """Tell what the replicas declare of a capability that none of them ran."""
        mapping = self._services.get(call.service)
        if mapping is None:
            return None
        declared = [
            entry.capabilities[call.capability].side_effects
            for entry in self.memory.agents
            if entry.workload_name == mapping.workload
            and call.capability in entry.capabilities
        ]
        return any(declared) if declared else None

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
                error = CapabilityError("Invalid Service deadline", 400)
                AgentReply(entry.service_replies, request_id, now + 1).send(
                    Outcome(error=error)
                )
                return
            workload = entry.workload_name
            caller = None if workload is None else Caller("workload", workload)
            reply = AgentReply(entry.service_replies, request_id, deadline)
            try:
                call = self._agent_call(payload, reply, caller, key)
            except CapabilityError as error:
                self._refuse_malformed_unlocked(payload, reply, caller, error)
                return
            self._submit_unlocked(call)

    def _refuse_malformed_unlocked(
        self,
        payload: dict[str, Any],
        reply: AgentReply,
        caller: Caller | None,
        error: CapabilityError,
    ) -> None:
        """Count, record and answer a request that is not a call; it may have no names."""
        service, capability = payload.get("service"), payload.get("capability")
        if valid_name(service) and valid_name(capability):
            call = ServiceCall(
                service, capability, {}, False, reply, caller=caller, source="agent"
            )
            self._reject_unlocked(call, error)
        else:
            self._refuse_unlocked(caller, service, error.code)
            self._answer(reply, Outcome(error=error))

    @staticmethod
    def _agent_call(
        payload: dict[str, Any],
        reply: AgentReply,
        caller: Caller | None,
        key: AttemptKey,
    ) -> ServiceCall:
        """Read the request of an agent, which may call capabilities with side effects.

        The agents are the user's own code: permissions are for callers from outside.
        """
        service, capability = payload.get("service"), payload.get("capability")
        arguments = payload.get("arguments")
        if not (
            valid_name(service)
            and valid_name(capability)
            and isinstance(arguments, str)
        ):
            raise CapabilityError("Invalid Service request", 400)
        try:
            args = json.loads(arguments)
        except (ValueError, RecursionError) as error:
            raise CapabilityError("Invalid Service arguments", 400) from error
        if not isinstance(args, dict):
            raise CapabilityError("Expected capability arguments by name", 400)
        return ServiceCall(
            service,
            capability,
            args,
            True,
            reply,
            deadline=reply.deadline,
            caller=caller,
            owner=key,
            source="agent",
        )

    def submit(self, call: ServiceCall) -> None:
        """Take a Service call, whoever makes it, without blocking.

        The reply of the call gets exactly one outcome, during this method or later,
        refusals included: nothing is raised for them.

        Args:
            call: The call, with where to answer.
        """
        with self._lock:
            self._submit_unlocked(call)

    def _submit_unlocked(self, call: ServiceCall) -> None:
        try:
            self._admit_unlocked(call)
        except CapabilityError as error:
            self._reject_unlocked(call, error)

    def _admit_unlocked(self, call: ServiceCall) -> None:
        """Send a call to a replica, or put it in line."""
        if self._closed:
            raise _shutting_down()
        now = time.time()
        if call.deadline is not None and call.deadline <= now:
            raise CapabilityError("Service call timed out before dispatch", 504)
        self._advance_services_unlocked(now)
        if call.owner is not None:
            owners = [other.call.owner for other in self._pending.values()]
            owners += [other.call.owner for other in self._queued]
            pending = owners.count(call.owner)
            if pending >= self.service_max_pending:
                raise CapabilityError(
                    f"This caller already has {pending} Service calls pending", 429
                )
        try:
            self._dispatch_unlocked(call)
        except CapabilityError as error:
            if error.code != 429 or not call.waits:
                raise
            self._queued.append(self._in_line(call, now))

    def _in_line(self, call: ServiceCall, now: float) -> _WaitingCall:
        """Tell until when a call waits, once a busy replica that could take it is known."""
        for entry, key in self._candidates(call):
            try:
                spec = self._check_entry(
                    entry, call.capability, call.args, call.allow_side_effects
                )
            except CapabilityError:
                continue
            until = now + spec.timeout if call.deadline is None else call.deadline
            return _WaitingCall(call, until, None if call.replica is None else key)
        raise CapabilityError(f"Service '{call.service}' has no ready replica", 409)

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

        It blocks until the outcome, but never waits for a busy replica.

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
        reply = WaitingReply()
        self.submit(
            ServiceCall(
                service,
                capability,
                args,
                allow_side_effects,
                reply,
                deadline=deadline,
                caller=None if route is None else Caller("route", route),
                source="gateway",
                waits=False,
            )
        )
        return self._wait_for_result(reply)

    def _dispatch_unlocked(
        self, call: ServiceCall, replica_key: AttemptKey | None = None
    ) -> None:
        """Send a call to a free replica, or raise why there is none."""
        entry, key, channel, spec = self._select_service(call, replica_key)
        now = time.time()
        deadline = now + spec.timeout
        if call.deadline is not None:
            deadline = min(deadline, call.deadline)
        if now >= deadline:
            raise CapabilityError("Service call timed out before dispatch", 504)
        request_id = uuid.uuid4().hex
        pending = _PendingCall(
            entry.name,
            key,
            call,
            deadline,
            spec.side_effects,
        )
        self._pending[request_id] = pending
        self._executing[request_id] = key
        self._count_unlocked(pending, call.caller, call.service, entry, call.capability)
        self._send_unlocked(channel, entry.name, request_id, spec, call.args, deadline)

    def _count_unlocked(
        self,
        call: _PendingCall,
        caller: Caller | None,
        service: str,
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
                raise _shutting_down()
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

    def _candidates(
        self, call: ServiceCall, replica_key: AttemptKey | None = None
    ) -> list[tuple[AgentEntry, AttemptKey]]:
        """Return the ready replicas a call may go to, busy ones included.

        Args:
            call: The call.
            replica_key: The attempt of the exact replica that a call in line asked for.
        """
        mapping = self._services.get(call.service)
        if mapping is None:
            raise CapabilityError(
                f"Unknown Service '{call.service}'. Declare it with "
                "`apply_service(ServiceSpec(...))`, or under `services` in the manifest",
                404,
            )
        ready = list(self._ready_replicas_unlocked(mapping.workload))
        if call.replica is None:
            return ready
        named = f"'{call.replica}' of Service '{call.service}'"
        exact = [item for item in ready if item[0].name == call.replica]
        if replica_key is not None and [key for _, key in exact] != [replica_key]:
            raise CapabilityError(f"Replica {named} is no longer available", 409)
        if exact:
            return exact
        entry = self.memory.get_agent(call.replica)
        if entry is None or entry.workload_name != mapping.workload:
            raise CapabilityError(
                f"Service '{call.service}' has no replica '{call.replica}'", 404
            )
        raise CapabilityError(f"Replica {named} is not ready", 409)

    def _select_service(
        self, call: ServiceCall, replica_key: AttemptKey | None
    ) -> tuple[AgentEntry, AttemptKey, MessageChannel, CapabilitySpec]:
        saturated = False
        incompatible = None
        for entry, key in self._candidates(call, replica_key):
            try:
                spec = self._check_entry(
                    entry, call.capability, call.args, call.allow_side_effects
                )
            except CapabilityError as error:
                incompatible = error
                continue
            channel = entry.capability_channel
            if channel is None or entry.current_attempt_key != key:
                continue
            if key in self._executing.values():
                saturated = True
                continue
            return entry, key, channel, spec
        if saturated:
            raise CapabilityError(f"Service '{call.service}' has no free replica", 429)
        if incompatible is not None:
            raise incompatible
        raise CapabilityError(f"Service '{call.service}' has no ready replica", 409)

    def advance_services(self) -> None:
        """Expire the Service calls out of time and serve the waiting ones."""
        with self._lock:
            self._advance_services_unlocked(time.time())

    def _advance_services_unlocked(self, now: float) -> None:
        expired = [
            request_id
            for request_id, pending in self._pending.items()
            if pending.deadline <= now
        ]
        for request_id in expired:
            self._expire_unlocked(request_id)
        # Every replica is busy, or none is ready, for these: once is enough.
        unavailable: set[tuple[str, str, str | None]] = set()
        still = []
        for waiting in self._queued:
            call = waiting.call
            if waiting.until <= now:
                self._reject_unlocked(
                    call, CapabilityError("No replica was free in time", 504)
                )
                continue
            if call.owner in self._stopping:
                # It may still wait for the answer, in `on_stop()`.
                error = CapabilityError("The calling agent is stopping", 503)
                error.interrupted = call.owner in self._asked_to_stop
                self._reject_unlocked(call, error)
                continue
            target = (call.service, call.capability, call.replica)
            if target not in unavailable:
                try:
                    self._dispatch_unlocked(call, waiting.replica_key)
                    continue
                except CapabilityError as error:
                    # Another replica may become ready, but not the exact one.
                    waits_for = (429,) if call.replica else (409, 429)
                    if error.code not in waits_for:
                        self._reject_unlocked(call, error)
                        continue
                    unavailable.add(target)
            still.append(waiting)
        self._queued = still

    def replicas(self, workload: str) -> list[Replica]:
        """Return the agents of a workload as the Services see them, by name."""
        with self._lock:
            ready = {entry.name for entry, _ in self._ready_replicas_unlocked(workload)}
            busy = set(self._executing.values())
        return [
            Replica(entry, entry.name in ready, entry.current_attempt_key in busy)
            for entry in sorted(self.memory.agents, key=lambda entry: entry.name)
            if entry.workload_name == workload
        ]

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
            self._stopping_unlocked(agent_name, key)

    def _stopping_unlocked(self, agent_name: str, key: AttemptKey) -> None:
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

    def stop_requested(self, agent_name: str, key: AttemptKey) -> None:
        """Do the same for an attempt that is stopped on purpose.

        The calls it leaves without an answer are not failures.
        """
        with self._lock:
            self._stopping_unlocked(agent_name, key)
            if key in self._stopping:
                self._asked_to_stop.add(key)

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
            asked = key in self._asked_to_stop
            self._asked_to_stop.discard(key)
            for request_id, attempt in list(self._executing.items()):
                if attempt == key:
                    del self._executing[request_id]
            # Nobody is left to answer.
            for request_id, call in list(self._pending.items()):
                if call.call.owner == key:
                    del self._pending[request_id]
                    self._record(
                        call.call,
                        Outcome(
                            None,
                            _caller_ended(asked),
                            call.agent_name,
                            call.side_effects,
                        ),
                    )
            for waiting in self._queued:
                if waiting.call.owner == key:
                    self._refuse_unlocked(
                        waiting.call.caller, waiting.call.service, 503
                    )
                    effects = self._has_side_effects(waiting.call)
                    self._record(
                        waiting.call,
                        Outcome(error=_caller_ended(asked), side_effects=effects),
                    )
            self._queued = [
                waiting for waiting in self._queued if waiting.call.owner != key
            ]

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
                self._finish(
                    call, error=self._lost(call, "Capability call timed out", 504)
                )
            elif payload.get("ok") is True:
                self._finish(call, result=payload.get("result"))
            elif (reason := payload.get("reason")) is not None:
                text, data = str(payload.get("error")), payload.get("error_data")
                self._finish(call, error=received_error(text, 422, reason, data))
            else:
                message = f"{payload.get('error_type')}: {payload.get('error')}"
                error = CapabilityError(message, 500)
                error.interrupted = payload.get("interrupted") is True or (
                    payload.get("stopping") is True and key in self._asked_to_stop
                )
                self._finish(call, error=error)

    def close(self) -> None:
        """Answer every call, in line or running, with 503 and refuse the next ones.

        Also discards the current request queue of every agent: the broker is
        its writer, and an unread request left in a process queue could hold
        the interpreter at exit. Call it once the agents are stopped.
        """
        with self._lock:
            self._closed = True
            self._ready.clear()
            self._executing.clear()
            self._stopping.clear()
            self._fail_unlocked(list(self._pending), _SHUTTING_DOWN, 503)
            self._asked_to_stop.clear()
            for waiting in self._queued:
                self._reject_unlocked(waiting.call, _shutting_down())
            self._queued = []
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

    def _wait_for_result(self, reply: WaitingReply) -> Any:
        """Block until the outcome of a call that waits in this thread.

        It keeps the time by itself: the router may be late.
        """
        with self._lock:
            sent = [
                (request_id, call.deadline)
                for request_id, call in self._pending.items()
                if call.call.reply is reply
            ]
        # None is there when the outcome already is.
        for request_id, deadline in sent:
            if not reply.done.wait(max(0.0, deadline - time.time())):
                with self._lock:
                    if request_id in self._pending:
                        self._expire_unlocked(request_id)
        reply.done.wait()
        if reply.outcome.error is not None:
            raise reply.outcome.error
        return reply.outcome.result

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

    def _fail_unlocked(self, request_ids: list[str], message: str, code: int) -> None:
        """Fail the given calls; the caller holds the lock."""
        for request_id in request_ids:
            call = self._pending.pop(request_id, None)
            if call is not None:
                self._finish(call, error=self._lost(call, message, code))
