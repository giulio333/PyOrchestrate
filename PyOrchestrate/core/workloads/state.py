"""Immutable workload status and controller-owned records."""

from dataclasses import dataclass, field, replace
from typing import NamedTuple
from uuid import UUID, uuid4

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind
from PyOrchestrate.core.base.base import BaseClass
from PyOrchestrate.core.workloads.spec import (
    Declaration,
    DeploymentSpec,
    JobSpec,
    JobStart,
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
class UnmetDependency:
    """A workload that another one waits for before it starts."""

    name: str
    reason: str
    """Why the wait goes on, to read after the name: ``"is not ready"``."""


@dataclass(frozen=True)
class WorkloadSnapshot:
    """A point-in-time view of accepted intent and observed execution."""

    name: str
    workload_id: UUID
    """Of a Job, the identifier of its last run: each run has another one.

    Before the first run it is provisional, and the event history never has it.
    """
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
    """How the last run of a Job ended; None while it is open or before the first."""
    attempts_started: int
    next_retry_delay: float | None
    reason: str | None
    spec_version: int
    template_revision: int
    instance_revisions: tuple[RevisionCount, ...]
    start: str | None = None
    """``"auto"`` or ``"manual"``; None for a Deployment."""
    runs_started: int | None = None
    """The runs since the Job was defined, 0 if it never ran; None for a Deployment."""
    edited_since_run: bool | None = None
    """Whether the next run of a Job uses another definition than the last one.

    ``start`` and the values of the ConfigMaps do not count. None for a Deployment.
    """
    progress: int | None = None
    """The percentage that the current or last attempt of a Job reported.

    From 0 to 100, see ``BaseAgent.report_progress``. None before the first report
    of an attempt, and always for a Deployment.
    """
    depends_on: tuple[str, ...] = ()
    """The workloads that must be there before a replica or an attempt starts."""
    waiting_for: tuple[UnmetDependency, ...] = ()
    """What keeps a replica or an attempt from starting now, among ``depends_on``.

    Empty when nothing has to start, even if a dependency is down.
    """
    description: str | None = None
    """What the workload is for, as its author wrote it."""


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
    depends_on: tuple[str, ...] = ()
    description: str | None = None


@dataclass(frozen=True)
class AcceptedJob:
    """The definition of a Job, with its configuration values.

    Two are equal when their author chose the same: running a Job changes nothing
    here, even when its ConfigMaps have other values.
    """

    name: str
    managed: bool
    """Whether a manifest manages the Job; False for one that only code applied."""
    max_attempts: int
    start: JobStart
    definition_key: tuple[object, ...]
    source: JobSpec = field(compare=False)
    """What was applied, with its ConfigMap references."""
    declaration: Declaration
    version: str = field(compare=False)
    """Another one after each edit, and for a Job removed and defined again."""
    depends_on: tuple[str, ...] = ()
    description: str | None = None

    @property
    def agent_class(self) -> type[AgentProtocol]:
        return self.source.template.agent_class


@dataclass(frozen=True)
class ClassInUse:
    """An agent class that a workload runs."""

    workload: str
    kind: str
    """``"deployment"`` or ``"job"``."""
    agent_class: type[AgentProtocol]
    current: bool
    """False when only replicas of an older revision still run it."""


_HEALTHY_AFTER = 600.0
"""Seconds of being ready after which the earlier failures are forgotten."""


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

    def end_ready(self, now: float) -> None:
        """Record that the instance is not ready anymore."""
        if self.ready_since is not None and now - self.ready_since >= _HEALTHY_AFTER:
            self.failure_streak = 0
        self.ready_since = None


class JobTicket(NamedTuple):
    """What the start of a run was decided on, to notice what changes meanwhile."""

    run_id: UUID
    spec_version: int
    spec: JobSpec
    """As applied, with the ConfigMap references to resolve."""


@dataclass
class Run:
    """One execution of a Job, or the whole life of a Deployment."""

    id: UUID = field(default_factory=uuid4)
    attempts_started: int = 0
    cancelled: bool = False
    result: OutcomeKind | None = None
    reason: str | None = None
    progress: int | None = None
    """What the last attempt reported, from 0 to 100."""
    last_instance: UUID | None = None
    """The instance launched last, which a Job forgets when it ends."""
    # What a Job is edited into while it runs is for its next run.
    revision: TemplateRevision | None = None
    max_attempts: int | None = None
    definition: tuple[object, ...] | None = None


@dataclass
class WorkloadState:
    prepared: PreparedSpec
    revision: TemplateRevision = field(init=False)
    spec_version: int = field(default=1, init=False)
    minimum_revision: int = field(default=1, init=False)
    """Instances of an older revision are superseded: a rollout replaces them."""
    instances: dict[UUID, Instance] = field(default_factory=dict)
    removing: bool = False
    run: Run | None = field(default=None, init=False)
    """The last run of a Job, None before the first. A Deployment always has one."""
    runs_started: int = field(default=0, init=False)
    managed: bool = field(default=False, init=False)
    """Whether a manifest manages the Job, which code cannot undo."""
    succeeded: bool = field(default=False, init=False)
    """Whether any run of a Job has succeeded since it was defined."""
    _definition_id: UUID = field(default_factory=uuid4, init=False)
    """Of a Job from when it is defined until it is removed."""

    def __post_init__(self) -> None:
        self.revision = self.prepared.revision(1)
        if isinstance(self.prepared.spec, DeploymentSpec):
            self.run = Run()

    @property
    def id(self) -> UUID:
        return self._definition_id if self.run is None else self.run.id

    @property
    def has_open_run(self) -> bool:
        return self.run is not None and self.run.result is None

    @property
    def _definition(self) -> tuple[object, ...]:
        """What the next run of a Job uses, whatever the ConfigMaps hold."""
        spec = self.prepared.spec
        assert isinstance(spec, JobSpec)
        return self.prepared.definition_key, spec.max_attempts

    @property
    def edited_since_run(self) -> bool:
        return self.run is not None and self.run.definition != self._definition

    @property
    def launch_revision(self) -> TemplateRevision:
        """Return the revision a new instance runs."""
        if self.run is None or self.run.revision is None:
            return self.revision
        return self.run.revision

    def start_run(self, prepared: PreparedSpec | None = None) -> None:
        """Begin another run of a Job, with its definition of now.

        Args:
            prepared: The same definition, with the values the ConfigMaps have now.
        """
        if prepared is not None:
            # Told apart from the defaults again, it could come out different: a
            # constructor may take one from the date.
            declaration = self.prepared.declaration
            self._accept_template(replace(prepared, declaration=declaration))
        spec = self.prepared.spec
        assert isinstance(spec, JobSpec)
        self.run = Run(
            revision=self.revision,
            max_attempts=spec.max_attempts,
            definition=self._definition,
        )
        self.runs_started += 1

    def update_job(self, prepared: PreparedSpec, *, redeclare: bool = False) -> None:
        """Change what the next run uses; it starts nothing.

        Args:
            prepared: The definition.
            redeclare: Whether to take its ``declaration`` also when it changes
                nothing else, because it is what a manifest says word for word.
        """
        previous, current = self.prepared.spec, prepared.spec
        assert isinstance(previous, JobSpec) and isinstance(current, JobSpec)
        if (
            self.prepared.definition_key == prepared.definition_key
            and previous.max_attempts == current.max_attempts
            and previous.start == current.start
            and previous.depends_on == current.depends_on
            and previous.description == current.description
        ):
            # New values in a ConfigMap are read by the next run.
            if redeclare:
                declaration = prepared.declaration
                self.prepared = replace(self.prepared, declaration=declaration)
            return
        self.spec_version += 1
        self._accept_template(prepared)

    def _accept_template(self, prepared: PreparedSpec) -> None:
        if prepared.template_key != self.revision.template_key:
            self.revision = prepared.revision(self.revision.number + 1)
        self.prepared = prepared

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
        if changed or (
            (previous.replicas, previous.depends_on, previous.description)
            != (current.replicas, current.depends_on, current.description)
        ):
            self.spec_version += 1
        # Also when nothing changed: equal settings may come from another source.
        self._accept_template(prepared)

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
            spec.depends_on,
            spec.description,
        )

    def accepted_job(self) -> AcceptedJob:
        source, declaration = self.prepared.source, self.prepared.declaration
        key = self.prepared.definition_key
        assert source is not None and declaration is not None and key is not None
        return AcceptedJob(
            source.name,
            self.managed,
            source.max_attempts,
            source.start,
            key,
            source,
            declaration,
            f"{self._definition_id}.{self.spec_version}",
            source.depends_on,
            source.description,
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
        run = self.run
        if run is None or run.cancelled or run.result is not None or self.removing:
            return 0
        return spec.replicas if isinstance(spec, DeploymentSpec) else 1
