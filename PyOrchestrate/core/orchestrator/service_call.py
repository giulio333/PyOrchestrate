"""A call to a Service, and where its answer goes."""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass, field
import threading
import time
from typing import TYPE_CHECKING, Any, Protocol

from PyOrchestrate.core.capabilities import CapabilityError
from PyOrchestrate.core.orchestrator.event_store import CAPABILITY_INVOKED
from PyOrchestrate.core.utilities.messaging import ServiceMessage

if TYPE_CHECKING:
    from PyOrchestrate.core.attempt import AttemptKey
    from PyOrchestrate.core.orchestrator.call_ledger import Caller
    from PyOrchestrate.core.utilities.agent_line import AgentHub


@dataclass(frozen=True)
class Outcome:
    """How a call ended."""

    result: Any = None
    error: CapabilityError | None = None
    replica: str | None = None
    """The agent that took the call; None when no one did."""
    side_effects: bool | None = None
    """Whether the capability declares side effects; None when nobody declares it."""


def call_event(
    service: str,
    capability: str,
    source: str,
    caller: Caller | None,
    outcome: Outcome,
    seconds: float,
    shown_args: str | None = None,
) -> dict[str, Any]:
    """Return what the history says of a call, as `EventStore.record` takes it."""
    error = outcome.error
    result, severity = "ok", "INFO"
    if error is not None:
        result = "interrupted" if error.interrupted else str(error.code)
        expected = error.interrupted or error.reason is not None
        severity = "WARN" if expected else "ERROR"
    told = {
        "source": source,
        "caller": None if caller is None or caller.kind == "client" else caller.name,
        "service": service,
        "capability": capability,
        "outcome": result,
        "reason": error.reason if error else None,
        "error": str(error) if error else None,
        "duration_ms": str(round(seconds * 1000)),
        "side_effects": (
            None if outcome.side_effects is None else str(outcome.side_effects)
        ),
        "args": shown_args,
    }
    return {
        "category": "capability",
        "event_name": CAPABILITY_INVOKED,
        "agent": outcome.replica,
        "severity": severity,
        "data": {name: value for name, value in told.items() if value is not None},
    }


class Reply(Protocol):
    """Where the outcome of a call goes.

    `CapabilityBroker` calls it once for each call, under its own lock and from any
    thread: an implementation only hands the outcome over. It never waits, and never
    calls the broker back, which would wait for itself.
    """

    def send(self, outcome: Outcome) -> None: ...


@dataclass(frozen=True)
class AgentReply:
    """Answer an agent on its line."""

    hub: AgentHub
    key: AttemptKey
    """The attempt that called."""
    request_id: str
    deadline: float

    def send(self, outcome: Outcome) -> None:
        if time.time() >= self.deadline:
            # The agent keeps the time by itself, and has given up already.
            return
        error = outcome.error
        response = ServiceMessage.create_command_response(
            "orchestrator",
            "error" if error else "success",
            code=error.code if error else 0,
            error=str(error) if error else None,
            reason=error.reason if error else None,
            error_data=error.data if error else None,
            data={"result": outcome.result},
            request_id=self.request_id,
        )
        if error is not None and error.interrupted:
            # For the agent to pass on, if it lets the error through.
            response.payload["interrupted"] = True
        try:
            self.hub.tell(self.key, response)
        except Exception:
            # The attempt that called has already ended, or its line is broken:
            # nobody to tell, and the calls of the others must go on.
            pass


@dataclass(eq=False)
class WaitingReply:
    """Wake the thread that waits for the outcome."""

    done: threading.Event = field(default_factory=threading.Event)
    outcome: Outcome = Outcome()

    def send(self, outcome: Outcome) -> None:
        self.outcome = outcome
        self.done.set()


@dataclass(frozen=True, eq=False)
class ServiceCall:
    """What a caller asks of a Service."""

    service: str
    capability: str
    args: dict[str, Any]
    allow_side_effects: bool
    reply: Reply
    deadline: float | None = None
    """When the caller gives up, as ``time.time()``: it covers the wait for a replica too.

    None gives the call the capability's timeout to find a free replica, and the
    whole of it again to run.
    """
    caller: Caller | None = None
    """Who calls, for the counts; None leaves the call out of them."""
    owner: Hashable | None = None
    """Whose calls are limited together; None for no limit."""
    replica: str | None = None
    """The only agent that may take the call; None for any replica of the Service."""
    waits: bool = True
    """Whether it waits for a busy replica, or is refused with 429."""
    source: str = "other"
    """Where it comes from, for the history: ``agent``, ``gateway``, ``cli``, ``mcp``,
    ``console`` or ``other``."""
    shown_args: str | None = None
    """The arguments as the history shows them; None where they may be confidential."""
    started: float = field(default_factory=time.monotonic)
    """When it arrived, as ``time.monotonic()``."""
