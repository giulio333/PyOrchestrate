"""What an orchestrator and its agents say to each other: a class for each thing.

They travel on the line of an agent, which tells whose they are, so none of them
names its sender.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypeAlias

# No slots: with them pickle goes through Python code, and takes half as long again.


@dataclass(frozen=True)
class CallError:
    """Why a call failed, in place of its result."""

    code: int
    """The code of the ``CapabilityError`` that the caller gets."""
    text: str
    reason: str | None = None
    """The one of a ``ServiceError``, or None for an error that is not expected."""
    data: Any = None
    """What a ``ServiceError`` tells besides its text, as JSON has it."""
    interrupted: bool = False
    """Whether something was stopped on purpose, and nothing is wrong."""


# From an agent


@dataclass(frozen=True)
class AgentStarted:
    """The agent runs, and has not begun its ``setup()`` yet."""


@dataclass(frozen=True)
class AgentReady:
    """``setup()`` is done, and the capabilities of the agent can be called."""


@dataclass(frozen=True)
class AgentClosing:
    """The agent has done its work and takes no other calls: it is about to end."""


@dataclass(frozen=True)
class Heartbeat:
    """The agent is alive."""


@dataclass(frozen=True)
class Progress:
    """How far the Job of the agent has got."""

    percent: int
    """From 0 to 100."""


@dataclass(frozen=True)
class StateField:
    """A field of the state an agent reports.

    Attributes:
        name: Its name in the dataclass.
        schema: The JSON Schema of its value.
        description: The text in ``Annotated``, or None.
    """

    name: str
    schema: dict[str, Any]
    description: str | None


@dataclass(frozen=True)
class StateReport:
    """What the agent says of its state with ``BaseAgent.report_state``."""

    fields: tuple[StateField, ...]
    values: dict[str, Any]
    at: float
    """When it was reported, in seconds since the epoch."""


@dataclass(frozen=True)
class ServiceRequest:
    """The agent calls a Service."""

    request_id: str
    """Chosen by who asks. The answer has the same one."""
    service: str
    capability: str
    arguments: str
    """The arguments by name, as JSON."""
    deadline: float
    """When the agent gives up, as ``time.time()``."""


@dataclass(frozen=True)
class CapabilityResult:
    """The answer to a ``CapabilityCall``."""

    request_id: str
    result: Any = None
    """What the capability returned, as JSON has it."""
    error: CallError | None = None
    """None if the call succeeded."""
    expired: bool = False
    """Whether the call was not run, because it was past its deadline."""
    stopping: bool = False
    """Whether the error only says that the agent is stopping.

    The orchestrator knows if it was asked to, which decides whether the call was
    interrupted.
    """


AgentMessage: TypeAlias = (
    AgentStarted
    | AgentReady
    | AgentClosing
    | Heartbeat
    | Progress
    | StateReport
    | ServiceRequest
    | CapabilityResult
)
"""What an agent sends."""


# From the orchestrator


@dataclass(frozen=True)
class CapabilityCall:
    """The agent has to run one of its capabilities."""

    request_id: str
    capability: str
    args: dict[str, Any]
    deadline: float
    """After this ``time.time()`` the call must not be run any more."""


@dataclass(frozen=True)
class ServiceReply:
    """The answer to a ``ServiceRequest``."""

    request_id: str
    result: Any = None
    error: CallError | None = None
    """None if the call succeeded."""


OrchestratorMessage: TypeAlias = CapabilityCall | ServiceReply
"""What an orchestrator sends to an agent."""
