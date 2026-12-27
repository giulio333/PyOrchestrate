"""Lifecycle records shared by the agent runtime and orchestrator."""

from dataclasses import dataclass
from enum import Enum
from typing import Protocol
from uuid import UUID

from PyOrchestrate.core.base.exceptions import NonRecoverableException


@dataclass(frozen=True, slots=True)
class AttemptKey:
    instance_id: UUID
    generation: int


class OutcomeKind(Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNCONFIRMED = "unconfirmed"


@dataclass(frozen=True, slots=True)
class AttemptOutcome:
    kind: OutcomeKind
    reason: str | None = None
    retry: bool = True

    def __post_init__(self) -> None:
        if self.reason is not None:
            bounded = self.reason.encode("utf-8", errors="replace")[:120]
            object.__setattr__(self, "reason", bounded.decode("utf-8", errors="ignore"))

    @classmethod
    def failure(cls, error: BaseException) -> "AttemptOutcome":
        return cls(
            OutcomeKind.FAILED,
            f"{type(error).__name__}: {error}",
            retry=not isinstance(error, NonRecoverableException),
        )


class OutcomeWriter(Protocol):
    def publish(self, outcome: AttemptOutcome) -> None: ...

    def close(self) -> None: ...
