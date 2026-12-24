"""Immutable workload status and controller-owned records."""

from dataclasses import dataclass, field
from typing import NamedTuple
from uuid import UUID, uuid4

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind
from PyOrchestrate.core.base.base import BaseClass
from PyOrchestrate.core.workloads.spec import (
    Declaration,
    DeploymentSpec,
    PreparedSpec,
    TemplateRevision,
)


class WorkloadRef(NamedTuple):
    """The workload an instance is launched for."""

    name: str
    id: UUID
    kind: str
    """``"deployment"`` or ``"job"``."""


@dataclass(frozen=True)
class RevisionCount:
    """Number of existing workload instances pinned to a template revision."""

    revision: int
    instances: int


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
    available: int
    """Replicas that have been ready for at least ``Config.min_ready_time``."""
    result: OutcomeKind | None
    attempts_started: int
    next_retry_delay: float | None
    reason: str | None
    spec_version: int
    template_revision: int
    instance_revisions: tuple[RevisionCount, ...]


@dataclass(frozen=True)
class AcceptedDeployment:
    """The intent behind a Deployment, with its configuration values.

    Kept apart from `WorkloadSnapshot`, which the command interface sends out.
    """

    name: str
    agent_class: type[AgentProtocol]
    replicas: int
    template_key: tuple[object, ...]
    declaration: Declaration
    revision: int
    resolved: BaseClass.Config = field(compare=False)
    """The Config of the current revision, defaults included."""
    outdated: bool
    """Whether replicas stay on an older revision until a rollout."""


@dataclass(frozen=True)
class ClassInUse:
    """An agent class that a workload runs."""

    workload: str
    kind: str
    """``"deployment"`` or ``"job"``."""
    agent_class: type[AgentProtocol]
    current: bool
    """False when only replicas of an older revision still run it."""


@dataclass
class Instance:
    id: UUID
    name: str
    revision: TemplateRevision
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
    ready_since: float | None = None
    forced: bool = False
    """Whether the stop is followed by a termination if it is ignored."""

    def available_at(self, min_ready_time: float) -> float | None:
        """Return when the instance has served long enough to be trusted."""
        if self.ready_since is None or self.stopping:
            return None
        return self.ready_since + min_ready_time


@dataclass
class WorkloadState:
    prepared: PreparedSpec
    revision: TemplateRevision = field(init=False)
    spec_version: int = field(default=1, init=False)
    minimum_revision: int = field(default=1, init=False)
    """Instances of an older revision are superseded: a rollout replaces them."""
    id: UUID = field(default_factory=uuid4)
    instances: dict[UUID, Instance] = field(default_factory=dict)
    attempts_started: int = 0
    cancelled: bool = False
    removing: bool = False
    result: OutcomeKind | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        self.revision = self.prepared.revision(1)

    @property
    def ref(self) -> WorkloadRef:
        spec = self.prepared.spec
        kind = "deployment" if isinstance(spec, DeploymentSpec) else "job"
        return WorkloadRef(spec.name, self.id, kind)

    def update_deployment(self, prepared: PreparedSpec) -> None:
        previous, current = self.prepared.spec, prepared.spec
        assert isinstance(previous, DeploymentSpec) and isinstance(
            current, DeploymentSpec
        )
        changed = prepared.template_key != self.revision.template_key
        if changed:
            self.revision = prepared.revision(self.revision.number + 1)
        if changed or previous.replicas != current.replicas:
            self.spec_version += 1
        # Equal settings may come from another source.
        self.prepared = prepared

    def accepted(self) -> AcceptedDeployment:
        spec, declaration = self.prepared.spec, self.prepared.declaration
        config = self.revision.template.config
        assert isinstance(spec, DeploymentSpec)
        assert declaration is not None and config is not None
        number = self.revision.number
        return AcceptedDeployment(
            spec.name,
            spec.template.agent_class,
            spec.replicas,
            self.prepared.template_key,
            declaration,
            number,
            config,
            self.minimum_revision < number
            and any(item.revision.number < number for item in self.instances.values()),
        )

    def classes(self) -> tuple[ClassInUse, ...]:
        """Return the current class, then the ones older replicas still run."""
        name, _, kind = self.ref
        current = self.revision.template.agent_class
        older = dict.fromkeys(
            item.revision.template.agent_class for item in self.instances.values()
        )
        older.pop(current, None)
        return (
            ClassInUse(name, kind, current, True),
            *(ClassInUse(name, kind, cls, False) for cls in older),
        )

    @property
    def target(self) -> int:
        spec = self.prepared.spec
        if self.cancelled or self.removing or self.result is not None:
            return 0
        return spec.replicas if isinstance(spec, DeploymentSpec) else 1
