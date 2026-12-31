"""Serial workload ownership and admission."""

from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from dataclasses import replace
from itertools import count
from logging import getLogger
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import monotonic
from types import MappingProxyType
from typing import TypeVar
from uuid import UUID, uuid4

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.attempt import AttemptKey, AttemptOutcome, OutcomeKind
from PyOrchestrate.core.orchestrator.runtime_monitor import TerminalAttempt
from PyOrchestrate.core.orchestrator.worker_pool import WorkerPoolScheduler
from PyOrchestrate.core.workloads.config_map import (
    AcceptedConfigMap,
    ConfigMapSnapshot,
    PreparedConfigMap,
)
from PyOrchestrate.core.workloads.dependencies import (
    describe_cycle,
    find_cycle,
    hopeless_dependency,
    unmet_dependencies,
)
from PyOrchestrate.core.workloads.reconcile import reconcile, settle
from PyOrchestrate.core.workloads.spec import (
    DeploymentSpec,
    JobSpec,
    PreparedSpec,
    TemplateRevision,
    WorkloadSpec,
)
from PyOrchestrate.core.workloads.state import (
    AcceptedDeployment,
    AcceptedJob,
    ClassInUse,
    Instance,
    JobTicket,
    RevisionCount,
    Run,
    WorkloadRef,
    WorkloadSnapshot,
    WorkloadState,
)
from PyOrchestrate.core.workloads.waits import (
    WorkloadWaits,
    describe_delay,
    has_arrived,
)

logger = getLogger(__name__)
_Result = TypeVar("_Result")

_RETRY_AFTER_ERROR = 1.0


class WorkloadTypeError(ValueError):
    """The operation does not apply to the existing workload type."""


class WorkloadController:
    def __init__(
        self,
        pool: WorkerPoolScheduler,
        launch: Callable[[TemplateRevision, str, AttemptKey, WorkloadRef], None],
        stop: Callable[[str, AttemptKey], None],
        retire: Callable[[str, TerminalAttempt], None],
        terminate: Callable[[str, AttemptKey], None],
        min_ready_time: float,
        clock: Callable[[], float] = monotonic,
        warn: Callable[[str], None] = logger.warning,
    ):
        self.pool = pool
        self._launch = launch
        self._stop = stop
        self._retire = retire
        self._terminate = terminate
        self._min_ready_time = min_ready_time
        self._clock = clock
        self._warn = warn
        self._states: dict[str, WorkloadState] = {}
        self._attempts: dict[AttemptKey, tuple[WorkloadState, Instance]] = {}
        self._waiting: dict[UUID, tuple[WorkloadState, Instance]] = {}
        self._inbox: Queue[Callable[[], None]] = Queue()
        self._gate = Lock()
        self._thread: Thread | None = None
        self._admissions = count(1)
        self._intents = count(1)
        self._closing = False
        self._armed = False
        self._deadline: float | None = None
        self.closed = Event()
        self.drained = Event()
        self.drained.set()
        self.snapshots: tuple[WorkloadSnapshot, ...] = ()
        self._waits = WorkloadWaits(self._end_of_wait)
        self.config_maps: Mapping[str, AcceptedConfigMap] = MappingProxyType({})
        self.deployments: Mapping[str, AcceptedDeployment] = MappingProxyType({})
        """Published with the snapshots, without the ones being removed."""
        self.jobs: Mapping[str, AcceptedJob] = MappingProxyType({})
        """The same for the Jobs, whether a manifest manages them or not."""
        self.agent_classes: tuple[type[AgentProtocol], ...] = ()
        """The classes of every Deployment and managed Job, removed ones included."""
        self.accepted_classes: tuple[type[AgentProtocol], ...] = ()
        """The same with the classes of the other Jobs, in the order they came."""
        self.classes_in_use: tuple[ClassInUse, ...] = ()
        """Published with the snapshots."""
        self.used_config_maps: Mapping[str, tuple[str, ...]] = MappingProxyType({})
        """The names of the ConfigMaps each workload takes values from, Jobs too."""
        self.instance_names: frozenset[str] = frozenset()
        """The agents that run or will run again, published with the snapshots."""
        self.on_instances: Callable[[frozenset[UUID]], None] | None = None
        """Told after every change which instances still count: the ones that run or
        will run again, and the one of the last run of each Job."""

    def start(self) -> None:
        with self._gate:
            if self._thread is not None:
                return
            if self.closed.is_set():
                raise RuntimeError("Workload admissions are closed")
            self._thread = Thread(
                target=self._run, name="WorkloadController", daemon=True
            )
            self._thread.start()

    def _submit(self, operation: Callable[[], _Result]) -> _Result:
        future: Future[_Result] = Future()

        def run():
            try:
                if self.closed.is_set():
                    raise RuntimeError("Workload admissions are closed")
                future.set_result(operation())
            except Exception as error:
                future.set_exception(error)

        with self._gate:
            if self._thread is None:
                raise RuntimeError("Orchestrator has not started")
            if self.closed.is_set():
                raise RuntimeError("Workload admissions are closed")
            self._inbox.put(run)
        return future.result()

    def _submit_workload(
        self, operation: Callable[[], None], name: str | None = None
    ) -> WorkloadSnapshot | None:
        def reconcile_operation():
            operation()
            self._advance()
            return self.inspect(name) if name is not None else None

        return self._submit(reconcile_operation)

    def apply_config_map(
        self, prepared: PreparedConfigMap, keys: tuple[str, ...]
    ) -> ConfigMapSnapshot:
        def publish():
            name = prepared.name
            previous = self.config_maps.get(name)
            if previous is None or previous.prepared != prepared:
                version = 1 if previous is None else previous.snapshot.version + 1
                snapshot = ConfigMapSnapshot(name, version, keys)
                self.config_maps = MappingProxyType(
                    {**self.config_maps, name: AcceptedConfigMap(prepared, snapshot)}
                )
            else:
                snapshot = previous.snapshot
            self._advance()
            return snapshot

        return self._submit(publish)

    def _run(self) -> None:
        while True:
            if self.closed.is_set() and not self._attempts:
                with self._gate:
                    if self._inbox.empty():
                        return
            try:
                timeout = (
                    None
                    if self._deadline is None
                    else max(0, self._deadline - self._clock())
                )
                task = self._inbox.get(timeout=timeout)
            except Empty:
                self._advance()
            else:
                task()

    def inspect(self, name: str) -> WorkloadSnapshot:
        for snapshot in self.snapshots:
            if snapshot.name == name:
                return snapshot
        raise KeyError(name)

    def wait(self, name: str, timeout: float | None = None) -> WorkloadSnapshot:
        """Block until a Job has ended or a Deployment is ready; see `Orchestrator`."""
        snapshot = self._waits.wait(name, timeout)
        if snapshot is None:
            assert timeout is not None
            raise TimeoutError(describe_delay(self.inspect(name), timeout))
        return snapshot

    def _end_of_wait(self, name: str) -> WorkloadSnapshot | None:
        snapshot = self.inspect(name)
        if has_arrived(snapshot):
            return snapshot
        if snapshot.runs_started == 0:
            raise ValueError(f"Job {name!r} has never been run")
        is_job = snapshot.desired_replicas is None
        # The open run of a Job ends with the engine: it has a result to give.
        if self.closed.is_set() and (not is_job or self.drained.is_set()):
            raise RuntimeError("The orchestrator is shutting down")
        return None

    def apply(
        self,
        prepared: PreparedSpec,
        *,
        managed: bool = False,
        check_cycles: bool = True,
    ) -> WorkloadSnapshot:
        """Accept a workload.

        Args:
            prepared: The workload.
            managed: A Job is managed from when a manifest applies it.
            check_cycles: Whether to refuse a ``depends_on`` that forms a cycle.
                False for one of several changes that form none when all are made.
        """
        spec = prepared.spec

        def apply():
            self._refuse_outdated(prepared, "reapply the workload")
            state = self._states.get(spec.name)
            if state is not None:
                self._refuse_removing(state)
            if check_cycles:
                self._refuse_cycle(spec)
            if state is None:
                state = self._states[spec.name] = WorkloadState(prepared)
                if isinstance(spec, JobSpec) and spec.start == "auto":
                    state.start_run()
            elif type(state.prepared.spec) is not type(spec):
                raise ValueError(f"Conflicting workload spec for {spec.name!r}")
            elif isinstance(spec, JobSpec):
                state.update_job(prepared, redeclare=managed)
            else:
                state.update_deployment(prepared)
            state.managed = state.managed or managed
            self._remember_class(state)

        result = self._submit_workload(apply, spec.name)
        assert result is not None
        return result

    def manage_job(self, name: str) -> WorkloadSnapshot:
        """Hand a Job to the manifest as it is."""

        def manage():
            state = self._job(name)
            self._refuse_removing(state)
            state.managed = True
            self._remember_class(state)

        result = self._submit_workload(manage, name)
        assert result is not None
        return result

    def _refuse_cycle(self, spec: WorkloadSpec) -> None:
        graph = {
            name: state.prepared.spec.depends_on
            for name, state in self._states.items()
            if not state.removing
        }
        cycle = find_cycle(spec.name, {**graph, spec.name: spec.depends_on})
        if cycle is not None:
            raise ValueError(describe_cycle(cycle))

    def _refuse_outdated(self, prepared: PreparedSpec, advice: str) -> None:
        for used in prepared.config_maps:
            # By content: a map removed and created again restarts at version 1.
            accepted = self.config_maps.get(used.name)
            if accepted is None or accepted.prepared != used:
                raise ValueError(
                    f"ConfigMap {used.name!r} changed during validation; {advice}"
                )

    def _remember_class(self, state: WorkloadState) -> None:
        spec = state.prepared.spec
        agent_class = spec.template.agent_class
        if agent_class not in self.accepted_classes:
            self.accepted_classes = (*self.accepted_classes, agent_class)
        lasting = isinstance(spec, DeploymentSpec) or state.managed
        if lasting and agent_class not in self.agent_classes:
            self.agent_classes = (*self.agent_classes, agent_class)

    def _deployment(self, name: str) -> tuple[WorkloadState, DeploymentSpec]:
        state = self._states[name]
        self._refuse_removing(state)
        spec = state.prepared.spec
        if not isinstance(spec, DeploymentSpec):
            raise WorkloadTypeError(f"{name!r} is not a Deployment")
        return state, spec

    @staticmethod
    def _refuse_removing(state: WorkloadState) -> None:
        if state.removing:
            raise ValueError(f"Workload {state.prepared.spec.name!r} is being removed")

    def remove(self, name: str) -> None:
        def remove():
            self._states[name].removing = True

        self._submit_workload(remove)

    def remove_config_map(self, name: str) -> None:
        def remove():
            maps = dict(self.config_maps)
            del maps[name]
            self.config_maps = MappingProxyType(maps)

        self._submit(remove)

    def rollout(self, name: str) -> WorkloadSnapshot:
        def rollout():
            state, _ = self._deployment(name)
            state.minimum_revision = state.revision.number

        result = self._submit_workload(rollout, name)
        assert result is not None
        return result

    def scale(self, name: str, replicas: int) -> WorkloadSnapshot:
        def scale():
            state, spec = self._deployment(name)
            state.update_deployment(
                replace(state.prepared, spec=replace(spec, replicas=replicas))
            )

        result = self._submit_workload(scale, name)
        assert result is not None
        return result

    def _job(self, name: str) -> WorkloadState:
        state = self._states[name]
        if not isinstance(state.prepared.spec, JobSpec):
            raise WorkloadTypeError(f"{name!r} is not a Job")
        return state

    def _job_without_open_run(self, name: str) -> WorkloadState:
        state = self._job(name)
        self._refuse_removing(state)
        if state.has_open_run:
            # Also while a cancelled attempt has not stopped yet.
            raise ValueError(f"Job {name!r} has not ended")
        return state

    def job_to_run(self, name: str) -> JobTicket:
        """Return what `run_job` needs to start a run of a Job without an open one."""

        def read():
            state = self._job_without_open_run(name)
            assert state.prepared.source is not None
            return JobTicket(state.id, state.spec_version, state.prepared.source)

        return self._submit(read)

    def run_job(self, prepared: PreparedSpec, ticket: JobTicket) -> WorkloadSnapshot:
        """Start a run of a Job, unless it is no longer the one of the ticket."""
        name = prepared.spec.name

        def run():
            state = self._job_without_open_run(name)
            if state.id != ticket.run_id:
                raise ValueError(f"Job {name!r} was run or defined again meanwhile")
            if state.spec_version != ticket.spec_version:
                raise ValueError(f"Job {name!r} was changed meanwhile")
            self._refuse_outdated(prepared, "run the Job again")
            state.start_run(prepared)

        result = self._submit_workload(run, name)
        assert result is not None
        return result

    def cancel(self, name: str) -> WorkloadSnapshot:
        def cancel():
            self._cancel_run(self._job(name))

        result = self._submit_workload(cancel, name)
        assert result is not None
        return result

    @staticmethod
    def _cancel_run(state: WorkloadState) -> None:
        """Cancel the open run of a Job, if it has one."""
        run = state.run
        if run is not None and run.result is None:
            run.cancelled = True
            if all(item.key is None for item in state.instances.values()):
                run.result = OutcomeKind.CANCELLED

    def arm(self) -> None:
        if not self.closed.is_set():
            try:
                self._submit_workload(lambda: setattr(self, "_armed", True))
            except RuntimeError:
                if not self.closed.is_set():
                    raise

    def close(self) -> None:
        with self._gate:
            if self._thread is None:
                self.closed.set()
                return
        try:
            self._submit_workload(self._close)
        except RuntimeError:
            if not self.closed.is_set():
                raise

    def _close(self) -> None:
        self._closing = True
        for state in self._states.values():
            if isinstance(state.prepared.spec, JobSpec):
                self._cancel_run(state)
            elif state.run is not None:
                state.run.cancelled = True

    def observe(
        self, key: AttemptKey, *, active: bool = False, ready: bool | None = None
    ) -> None:
        def observe():
            current = self._attempts.get(key)
            if current is not None and not current[1].stopping:
                instance = current[1]
                instance.active |= active
                if ready is not None:
                    instance.ready = ready
                if not (instance.active and instance.ready):
                    instance.end_ready(self._clock())
                elif instance.ready_since is None:
                    instance.ready_since = self._clock()

        self._post(observe)

    def report_progress(self, key: AttemptKey, percent: int) -> None:
        def report():
            if current := self._attempts.get(key):
                run = current[0].run
                if run is not None and run.max_attempts is not None:  # A Job.
                    run.progress = percent

        self._post(report)

    def startup_expired(self, key: AttemptKey) -> None:
        def expired():
            if current := self._attempts.get(key):
                current[1].startup_expired = True

        self._post(expired)

    def wake(self) -> None:
        """Wake reconciliation after an injected clock changes."""
        self._post(lambda: None)

    def terminal(self, terminal: TerminalAttempt) -> None:
        self._post(lambda: self._consume(terminal))

    def _post(self, operation: Callable[[], None]) -> None:
        def run():
            try:
                operation()
            except Exception:
                logger.exception("Could not process workload observation")
            self._advance()

        self._inbox.put(run)

    def _consume(self, terminal: TerminalAttempt) -> None:
        current = self._attempts.pop(terminal.key, None)
        if current is None:
            return
        state, instance = current
        try:
            self._retire(instance.name, terminal)
        except Exception:
            logger.exception("Could not retire workload attempt %s", terminal.key)
        finally:
            self.pool.release(terminal.key)
        was_stopping = instance.stopping
        instance.intent_order = next(self._intents)
        settle(
            state,
            instance,
            terminal.outcome.kind,
            terminal.outcome.reason,
            self._clock(),
            terminal.outcome.retry,
        )
        if was_stopping or state.target == 0:
            del state.instances[instance.id]

    def _advance(self) -> None:
        now = self._clock()
        self._fail_hopeless_jobs()
        self._deadline = min(
            (
                deadline
                for state in self._states.values()
                if (deadline := self._try_reconcile(state, now)) is not None
            ),
            default=None,
        )
        self._states = {
            name: state
            for name, state in self._states.items()
            if state.instances or not state.removing
        }
        # Once all are reconciled: that may stop what another one depends on.
        for state in self._states.values():
            self._queue(state, now)
        if not self._closing:
            self._admit()
            if (
                self._armed
                and not self._attempts
                and not any(state.target for state in self._states.values())
            ):
                self._close()
        self.snapshots = tuple(
            self._snapshot(state, now) for state in self._states.values()
        )
        self.classes_in_use = tuple(
            item for state in self._states.values() for item in state.classes()
        )
        self.used_config_maps = MappingProxyType(
            {
                name: tuple(sorted({item.name for item in state.prepared.config_maps}))
                for name, state in self._states.items()
            }
        )
        self.instance_names = frozenset(
            item.name
            for state in self._states.values()
            for item in state.instances.values()
        )
        self.deployments = MappingProxyType(
            {
                name: state.accepted()
                for name, state in self._states.items()
                if isinstance(state.prepared.spec, DeploymentSpec)
                and not state.removing
            }
        )
        self.jobs = MappingProxyType(
            {
                name: state.accepted_job()
                for name, state in self._states.items()
                if isinstance(state.prepared.spec, JobSpec) and not state.removing
            }
        )
        if self.on_instances is not None:
            self.on_instances(self._instances_that_count())
        if self._closing:
            with self._gate:
                self.closed.set()
        if not self._attempts:
            self.drained.set()
        self._waits.published()

    def _instances_that_count(self) -> frozenset[UUID]:
        states = self._states.values()
        last = {
            state.run.last_instance
            for state in states
            if isinstance(state.prepared.spec, JobSpec)
            and state.run is not None
            and state.run.last_instance is not None
        }
        return frozenset(last.union(*(state.instances for state in states)))

    def _try_reconcile(self, state: WorkloadState, now: float) -> float | None:
        """Reconcile one workload and return when to look at it again.

        An error must not end the thread that moves every workload: the step is
        tried again shortly after.
        """
        try:
            return self._reconcile(state, now)
        except Exception:
            name = state.prepared.spec.name
            logger.exception("Could not reconcile workload %r", name)
            return now + _RETRY_AFTER_ERROR

    def _reconcile(self, state: WorkloadState, now: float) -> float | None:
        decision = reconcile(state, now, self._min_ready_time)
        for instance_id in decision.revoke:
            self._waiting.pop(instance_id, None)
            del state.instances[instance_id]
        for key in decision.stop:
            _, instance = self._attempts[key]
            self._stop(instance.name, key)
            instance.stopping = True
        for item in state.instances.values():
            replaced = item.revision.number < state.minimum_revision
            if (
                item.stopping
                and item.key is not None
                and not item.forced
                and (replaced or state.removing)
            ):
                # Its slot or its name is awaited: an ignored stop must end.
                self._terminate(item.name, item.key)
                item.forced = True
        for _ in range(decision.create):
            instance_id = uuid4()
            name = state.prepared.spec.name
            if state.instances or any(
                item.name == name
                for other in self._states.values()
                for item in other.instances.values()
            ):
                name = f"{name}-{instance_id.hex}"
            state.instances[instance_id] = Instance(
                instance_id,
                name,
                state.launch_revision,
                intent_order=next(self._intents),
            )
        return decision.deadline

    def _fail_hopeless_jobs(self) -> None:
        """End the Jobs that wait for a Job that ended without ever succeeding.

        Nothing would start them, and an orchestrator that is being joined would
        never end. A Deployment goes on waiting: it has no end of its own.
        """
        jobs = [
            state
            for state in self._states.values()
            if isinstance(state.prepared.spec, JobSpec)
            and state.prepared.spec.depends_on
        ]
        failed = True
        while failed:  # One that fails may be what another one waits for.
            failed = False
            for state in jobs:
                run = state.run
                if (
                    run is None
                    or state.target == 0
                    or any(item.key is not None for item in state.instances.values())
                ):
                    continue
                needed = hopeless_dependency(state, self._states)
                if needed is not None:
                    run.result = OutcomeKind.FAILED
                    run.reason = f"dependency {needed.name!r} {needed.reason}"
                    name = state.prepared.spec.name
                    self._warn(f"Job {name!r} failed without starting: {run.reason}")
                    failed = True

    def _queue(self, state: WorkloadState, now: float) -> None:
        """Put in line for a slot the instances that can start, and no other."""
        blocked = bool(unmet_dependencies(state, self._states))
        for item in state.instances.values():
            if item.key is not None or item.eligible_at > now:
                continue
            if blocked:
                self._waiting.pop(item.id, None)
            elif item.id not in self._waiting:
                item.intent_order = next(self._intents)
                self._waiting[item.id] = (state, item)

    def _admit(self) -> None:
        while self._waiting:
            instance_id = next(iter(self._waiting))
            state, instance = self._waiting[instance_id]
            key = AttemptKey(instance_id, instance.generation + 1)
            if not self.pool.try_reserve(key):
                return
            self.drained.clear()
            del self._waiting[instance_id]
            instance.admission_order = next(self._admissions)
            instance.generation = key.generation
            instance.key = key
            assert state.run is not None  # Without one it has no instances.
            state.run.attempts_started += 1
            state.run.progress = None
            state.run.last_instance = instance_id
            self._attempts[key] = (state, instance)
            try:
                self._launch(instance.revision, instance.name, key, state.ref)
            except Exception as error:
                self.terminal(TerminalAttempt(key, AttemptOutcome.failure(error)))

    def _snapshot(self, state: WorkloadState, now: float) -> WorkloadSnapshot:
        instances = tuple(state.instances.values())
        spec = state.prepared.spec
        job = spec if isinstance(spec, JobSpec) else None
        run = state.run or Run()
        counts = Counter(item.revision.number for item in instances)
        return WorkloadSnapshot(
            spec.name,
            state.id,
            state.ref.kind,
            spec.replicas if isinstance(spec, DeploymentSpec) else None,
            sum(item.key is None for item in instances),
            sum(
                item.key is not None and not item.active and not item.stopping
                for item in instances
            ),
            sum(item.active and not item.stopping for item in instances),
            sum(item.ready and item.active and not item.stopping for item in instances),
            sum(item.stopping for item in instances),
            sum(
                (available_at := item.available_at(self._min_ready_time)) is not None
                and available_at <= now
                for item in instances
            ),
            run.result,
            run.attempts_started,
            min(
                (
                    item.eligible_at - now
                    for item in instances
                    if item.key is None and item.eligible_at > now
                ),
                default=None,
            ),
            (
                "startup budget expired; waiting for launch to settle"
                if any(item.startup_expired for item in instances)
                else run.reason
            ),
            state.spec_version,
            state.revision.number,
            tuple(RevisionCount(number, counts[number]) for number in sorted(counts)),
            job.start if job else None,
            state.runs_started if job else None,
            state.edited_since_run if job else None,
            run.progress if job else None,
            spec.depends_on,
            (
                unmet_dependencies(state, self._states)
                if any(item.key is None for item in instances)
                else ()
            ),
            spec.description,
        )
