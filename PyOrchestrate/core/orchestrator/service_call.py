"""A call to a Service, and where its answer goes."""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass, field
import threading
import time
from typing import TYPE_CHECKING, Any, Protocol

from PyOrchestrate.core.capabilities import CapabilityError
from PyOrchestrate.core.utilities.messaging import ServiceMessage

if TYPE_CHECKING:
    from PyOrchestrate.core.orchestrator.call_ledger import Caller
    from PyOrchestrate.core.utilities.messaging import MessageChannel


@dataclass(frozen=True)
class Outcome:
    """How a call ended."""

    result: Any = None
    error: CapabilityError | None = None
    replica: str | None = None
    """The agent that took the call; None when no one did."""
    side_effects: bool | None = None
    """Whether the capability declares side effects; None when nobody declares it."""


class Reply(Protocol):
    """Where the outcome of a call goes.

    `CapabilityBroker` calls it once for each call, under its own lock and from any
    thread: an implementation only hands the outcome over. It never waits, and never
    calls the broker back, which would wait for itself.
    """

    def send(self, outcome: Outcome) -> None: ...


@dataclass(frozen=True)
class AgentReply:
    """Answer an agent on the queue of its Service replies."""

    channel: MessageChannel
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
            self.channel.send("", response)
        except Exception:
            # The caller generation has already retired, or its queue is broken:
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
