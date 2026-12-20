"""Immutable workload status and controller-owned records."""

from dataclasses import dataclass, field
from uuid import UUID, uuid4

from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind


@dataclass(frozen=True)
class WorkloadSnapshot:
    """A point-in-time view of accepted intent and observed execution."""

    name: str
    workload_id: UUID
    workload_type: str
    desired_replicas: int | None
    queued: int
    starting: int
    active: int
    ready: int
    stopping: int
    result: OutcomeKind | None
    attempts_started: int
    next_retry_delay: float | None
    reason: str | None


from PyOrchestrate.core.workloads.spec import DeploymentSpec, PreparedSpec


@dataclass
class Instance:
    id: UUID
    name: str
    generation: int = 0
    key: AttemptKey | None = None
    active: bool = False
    ready: bool = False
    stopping: bool = False
    eligible_at: float = 0
    failure_streak: int = 0
    admission_order: int = 0
    intent_order: int = 0
    startup_expired: bool = False


@dataclass
class WorkloadState:
    prepared: PreparedSpec
    id: UUID = field(default_factory=uuid4)
    instances: dict[UUID, Instance] = field(default_factory=dict)
    attempts_started: int = 0
    cancelled: bool = False
    result: OutcomeKind | None = None
    reason: str | None = None

    @property
    def target(self) -> int:
        spec = self.prepared.spec
        if self.cancelled or self.result is not None:
            return 0
        return spec.replicas if isinstance(spec, DeploymentSpec) else 1
