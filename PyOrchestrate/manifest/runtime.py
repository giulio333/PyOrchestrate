"""Apply manifests to a running orchestrator, and read one back from it."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from threading import Lock

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator
from PyOrchestrate.core.orchestrator.resources import Resources
from PyOrchestrate.core.workloads.config_map import (
    ConfigMapSpec,
    PreparedConfigMap,
)
from PyOrchestrate.core.workloads.spec import (
    Declaration,
    DeploymentSpec,
    JobSpec,
    PreparedSpec,
)
from PyOrchestrate.core.workloads.state import AcceptedDeployment, AcceptedJob
from PyOrchestrate.manifest.catalog import describe_agents
from PyOrchestrate.manifest.compiler import (
    CompiledManifest,
    _Compiled,
    _CompiledJob,
    _compile,
    _describe,
)
from PyOrchestrate.manifest.projection import (
    LiveManifest,
    can_express,
    collect_level_of,
    commands_of,
    logger_of,
    describe_job,
    project,
)
from PyOrchestrate.manifest.yaml_loader import ManifestError
from PyOrchestrate.web_interface.gateway_routes import RouteSpec


@dataclass(frozen=True)
class Change:
    """One difference between the manifest and the running orchestrator."""

    kind: str
    """``orchestrator``, ``configMap``, ``deployment``, ``service``, ``route`` or
    ``job``."""
    name: str
    """The resource name; the path of a Route."""
    action: str
    """``create``, ``update``, ``delete``, or ``rollout`` when replicas are replaced."""
    detail: str = ""
    """What differs, without configuration values."""


@dataclass(frozen=True)
class ApplyResult:
    """The outcome of applying a manifest."""

    generation: int
    """The orchestrator's count of changes, whatever made them."""
    changes: tuple[Change, ...]
    """The differences, in the order they are applied."""
    dry_run: bool
    """Whether the changes were only computed."""
    jobs: Mapping[str, str | None] = field(default_factory=dict)
    """The version of each Job the manifest names, as found; None for a new one."""


class ManifestConflict(ManifestError):
    """A valid manifest that cannot be applied to the orchestrator as it is now."""


class ManifestApplyError(RuntimeError):
    """The orchestrator refused a change after others had been applied.

    Attributes:
        applied: The changes that took effect.
    """

    def __init__(self, change: Change, reason: str, applied: tuple[Change, ...]):
        done = ", ".join(f"{item.kind} {item.name}" for item in applied) or "nothing"
        super().__init__(
            f"{change.kind} {change.name}: {reason} (already applied: {done})"
        )
        self.applied = applied


@dataclass(frozen=True)
class _Wanted:
    """What a manifest asks for, by name, checked against the current values."""

    max_workers: int
    config_maps: dict[str, tuple[ConfigMapSpec, PreparedConfigMap]]
    deployments: dict[str, PreparedSpec]
    services: dict[str, ServiceSpec]
    routes: dict[str, RouteSpec]
    jobs: Mapping[str, _CompiledJob]


@dataclass(frozen=True)
class _Step:
    change: Change
    run: Callable[[], object]


def _wanted(compiled: _Compiled) -> _Wanted:
    manifest, maps = compiled.manifest, compiled.config_maps
    routes = manifest.gateway.routes if manifest.gateway else ()
    return _Wanted(
        manifest.max_workers,
        {spec.name: (spec, maps[spec.name]) for spec in manifest.config_maps},
        dict(compiled.deployments),
        {spec.name: spec for spec in manifest.services},
        {str(route.path): route for route in routes},
        compiled.jobs,
    )


def _sources(declaration: Declaration, ignored: frozenset[str]) -> tuple[dict, ...]:
    """Tell where each setting comes from."""
    return tuple(
        {name: value for name, value in part.items() if name not in ignored}
        for part in (declaration.values, declaration.refs)
    )


def _written_fields(document: Mapping[str, object], name: str) -> set[str]:
    deployments = document["deployments"]
    assert isinstance(deployments, Mapping)  # The document was compiled.
    entry = deployments[name]
    return {*entry.get("config", {}), *entry.get("configRefs", {})}


def _dependency_details(
    old: tuple[str, ...], new: DeploymentSpec | JobSpec
) -> list[str]:
    if old == new.depends_on:
        return []
    names = " and ".join(new.depends_on)
    return [f"depends on {names}" if names else "depends on nothing"]


def _description_details(old: str | None, new: DeploymentSpec | JobSpec) -> list[str]:
    if old == new.description:
        return []
    return ["description changed" if new.description else "description removed"]


def _touched(jobs: list[str]) -> ManifestConflict:
    return ManifestConflict(
        "these Jobs were created, changed or removed meanwhile: "
        f"{', '.join(jobs)}; try again"
    )


class ManifestRuntime:
    """Keeps a running orchestrator in line with a manifest.

    The manifest is the complete desired state, compared with what is running
    whatever created it: another manifest, a command or Python code. The parts
    a manifest cannot express are kept. Agent code is not reloaded.
    """

    def __init__(
        self,
        orchestrator: Orchestrator,
        manifest: CompiledManifest | None = None,
        agents: Mapping[str, type[AgentProtocol]] | None = None,
    ) -> None:
        """Manage an orchestrator, started or about to start.

        Args:
            orchestrator: The orchestrator.
            manifest: The manifest it is started from; None if from code.
            agents: The agent classes a manifest may name, besides those of the
                workloads the orchestrator was given.
        """
        self.orchestrator = orchestrator
        self._from_code = manifest is None
        self._commands = (
            commands_of(orchestrator.config) if manifest is None else manifest.commands
        )
        self._logger = (
            logger_of(orchestrator.config) if manifest is None else manifest.logger
        )
        self._collect_level = (
            collect_level_of(orchestrator.config)
            if manifest is None
            else manifest.logs_collect_level
        )
        self._agents = dict(agents or {})
        """The classes by the name they were given, which they keep."""
        self._naming = Lock()
        self._lock = Lock()

    @property
    def generation(self) -> int:
        """The orchestrator's count of changes, whatever made them."""
        return self.orchestrator.generation

    def _read(self) -> tuple[Resources, LiveManifest]:
        engine = self.orchestrator
        resources = engine.resources()
        # A name that changed with the other classes would make a file that was just
        # applied invalid.
        with self._naming:
            live = project(
                resources,
                engine.config,
                self._agents,
                self._commands,
                self._logger,
                self._collect_level,
            )
            self._agents = dict(live.agents)
        return resources, live

    def describe(self, job: str | None = None) -> dict[str, object]:
        """Return the running configuration as plain data, with its values.

        Args:
            job: The name of a Job to describe too. The document holds only the Jobs
                a manifest manages; this reads the others, one at a time.

        Returns:
            ``instance`` and ``generation``, which together tell whether anything
            changed; ``document``, the manifest of what is running; ``agents``, the
            classes a manifest may name, as ``describe_agents`` lists them;
            ``code_only``, the ``path`` and the ``text`` of what the document
            cannot express; ``gateway``, the ``port`` a ``gateway`` section has to
            repeat, None when no gateway is running. The document has that
            section only when there are Routes to list. With a ``job``, also
            ``job``: its ``name``, its ``version`` as in ``ApplyResult.jobs``,
            whether it is ``managed`` by the manifest, its ``entry`` for the
            ``jobs`` section, and the ``code_only`` parts of it.

        Raises:
            KeyError: If there is no Job with that name.
        """
        resources, live = self._read()
        gateway = self.orchestrator.config.gateway
        listening = self.orchestrator.gateway_address is not None
        return {
            "instance": self.orchestrator.instance_id,
            "generation": resources.generation,
            "document": live.document,
            "agents": describe_agents(live.agents),
            "code_only": [
                {"path": list(item.path), "text": item.text} for item in live.code_only
            ],
            "gateway": {"port": gateway.port} if gateway and listening else None,
            **({} if job is None else {"job": describe_job(live, job)}),
        }

    def apply(
        self,
        document: Mapping[str, object],
        *,
        dry_run: bool = False,
        prune: bool = False,
        expected_generation: int | None = None,
        expected_instance: str | None = None,
        expected_jobs: Mapping[str, str | None] | None = None,
    ) -> ApplyResult:
        """Bring the orchestrator to the state a manifest describes.

        Everything is checked before the first change. The call returns when the
        changes are accepted: replicas are replaced in the background.

        A Job that is already there is never started: a new definition is for its
        next run. One that only code applied is managed by the manifest from when a
        document names it.

        Args:
            document: The complete manifest as plain data.
            dry_run: Compute the changes without applying them. A manifest that
                could not be applied is still refused.
            prune: Allow removing the resources missing from the document. What
                a manifest cannot express is never removed, and neither is a Job
                that only code applied.
            expected_generation: Refuse to apply over any other generation.
            expected_instance: Refuse to apply to any other orchestrator, by the
                ``instance`` of ``describe``. One that is started again counts
                its generations from the start, so the same number may come back.
            expected_jobs: Refuse if a Job the document names has another version
                than here, by the ``jobs`` of a dry run. The generation does not
                count the Jobs a manifest does not manage yet.

        Returns:
            The changes and the resulting generation, which grows by one when
            something changed.

        Raises:
            ManifestConflict: If resources would be removed without ``prune``, a
                changed field needs a restart, a name is taken by a workload of the
                other type or by one still stopping, a new agent would lose settings
                made in code, the instance, the generation or the version of a Job
                is another one, the resources change meanwhile, or another call is
                in progress. Nothing has changed.
            ManifestError: If the document is invalid. Nothing has changed.
            ManifestApplyError: If the orchestrator refused a change, for example
                because it is shutting down. Apply the manifest again to finish.
        """
        if not self._lock.acquire(blocking=False):
            raise ManifestConflict("another apply is in progress")
        try:
            engine = self.orchestrator
            if engine._monitor_thread is None:
                raise ManifestConflict("the orchestrator has not started yet")
            if expected_instance not in (None, engine.instance_id):
                raise ManifestConflict(
                    "the orchestrator was started again: the instance is "
                    f"{engine.instance_id}, not {expected_instance}"
                )
            now, live = self._read()
            if expected_generation not in (None, now.generation):
                raise ManifestConflict(
                    f"the generation is {now.generation}, not {expected_generation}"
                )
            compiled = _compile(document, live.agents, live)
            seen = self._versions(compiled.jobs, live.jobs)
            if expected_jobs is not None:
                self._refuse_other_versions(seen, expected_jobs)
            created = [
                *(
                    ("deployment", n)
                    for n in compiled.deployments.keys() - now.deployments
                ),
                *(("job", n) for n in compiled.jobs.keys() - live.jobs),
            ]
            steps = self._plan(compiled, document, now, live, prune)
            changes = tuple(step.change for step in steps)
            if dry_run or not steps:
                return ApplyResult(now.generation, changes, dry_run, seen)
            # The outer lock keeps other changes out of the number returned.
            with engine._resources_lock:
                with engine._changing():
                    if self.generation != now.generation:
                        raise ManifestConflict(
                            "the resources changed while the manifest was being "
                            "checked; try again"
                        )
                    jobs = engine._controller.jobs
                    self._refuse_other_versions(self._versions(seen, jobs), seen)
                    for kind, name in created:
                        self._refuse_taken_name(kind, name)
                    self._run(steps)
                return ApplyResult(self.generation, changes, dry_run, seen)
        finally:
            self._lock.release()

    @staticmethod
    def _versions(
        names: Iterable[str], jobs: Mapping[str, AcceptedJob]
    ) -> dict[str, str | None]:
        return {name: jobs[name].version if name in jobs else None for name in names}

    @staticmethod
    def _refuse_other_versions(
        found: Mapping[str, str | None], expected: Mapping[str, str | None]
    ) -> None:
        names = [name for name, item in found.items() if expected.get(name) != item]
        if names:
            raise _touched(names)

    def _plan(
        self,
        compiled: _Compiled,
        document: Mapping[str, object],
        now: Resources,
        live: LiveManifest,
        prune: bool,
    ) -> list[_Step]:
        if fields := self._restart_fields(compiled.manifest, live):
            raise ManifestConflict(
                f"these fields only change with a restart: {', '.join(fields)}"
            )
        wanted = _wanted(compiled)
        removals = self._removals(wanted, now, live)
        if removals and not prune:
            names = ", ".join(f"{s.change.kind} {s.change.name}" for s in removals)
            raise ManifestConflict(f"removing resources requires prune: {names}")
        resize = self._resize(now.max_workers, wanted.max_workers)
        grows = wanted.max_workers > now.max_workers
        services = self._services(wanted, now)
        return [
            *(resize if grows else ()),
            *self._config_maps(wanted, now),
            # New Services first: a replica may call one as soon as what it depends
            # on is ready. One that moves waits for the workload it moves to.
            *(step for step in services if step.change.action == "create"),
            *self._deployments(wanted, document, now, live),
            *(step for step in services if step.change.action != "create"),
            *self._routes(wanted, now),
            *self._jobs(wanted, live),
            *removals,
            *(() if grows else resize),
        ]

    def _restart_fields(self, new: CompiledManifest, live: LiveManifest) -> list[str]:
        """Name the fields that differ and are only read at startup."""
        fields = []
        gateway = self.orchestrator.config.gateway
        if new.gateway is None:
            # It may be left out when all the Routes it would list are kept.
            kept = any(
                item.path[:2] == ("gateway", "routes") for item in live.code_only
            )
            if "gateway" in live.document and not kept:
                fields.append("gateway")
        elif gateway is None:
            fields.append("gateway")
        elif gateway.port != new.gateway.port:
            fields.append("gateway.port")
        # A program does not read the file again when it restarts.
        unstated = self._from_code and new.commands is None
        if new.commands != self._commands and not unstated:
            fields.append("orchestrator.commands")
        unstated = self._from_code and new.logger is None
        if new.logger != self._logger and not unstated:
            fields.append("orchestrator.logger")
        unstated = self._from_code and new.logs_collect_level is None
        if new.logs_collect_level != self._collect_level and not unstated:
            fields.append("orchestrator.logs")
        return fields

    def _run(self, steps: list[_Step]) -> None:
        done: list[Change] = []
        for step in steps:
            try:
                step.run()
            except Exception as error:
                closed = self.orchestrator._controller.closed.is_set()
                reason = (
                    "the orchestrator is shutting down" if closed else _describe(error)
                )
                raise ManifestApplyError(step.change, reason, tuple(done)) from error
            done.append(step.change)

    def _resize(self, old: int, new: int) -> list[_Step]:
        if new == old:
            return []
        change = Change("orchestrator", "maxWorkers", "update", f"{old} -> {new}")
        return [_Step(change, partial(self.orchestrator.resize, new))]

    def _config_maps(self, wanted: _Wanted, now: Resources) -> list[_Step]:
        steps = []
        for name, (spec, prepared) in wanted.config_maps.items():
            current = now.config_maps.get(name)
            if current is not None and current.prepared == prepared:
                continue
            action = "create" if current is None else "update"
            run = partial(self.orchestrator.apply_config_map, spec)
            steps.append(_Step(Change("configMap", name, action), run))
        return steps

    def _refuse_taken_name(self, kind: str, name: str) -> None:
        """Raise unless a workload of this name can be created now."""
        controller = self.orchestrator._controller
        if kind == "job" and name in controller.jobs:
            raise _touched([name])  # It was not there when the check began.
        for owner, taken in (
            ("Deployment", controller.deployments),
            ("Job", controller.jobs),
        ):
            if name in taken:
                raise ManifestConflict(
                    f"{kind} {name}: a {owner} has this name; remove it first, then "
                    "add it"
                )
        if any(item.name == name for item in self.orchestrator.workloads()):
            raise ManifestConflict(
                f"{kind} {name} was removed and is still stopping; try again"
            )

    def _has_open_run(self, name: str) -> bool:
        try:
            status = self.orchestrator.workload(name)
        except KeyError:  # Removed since it was read, which refuses the changes.
            return False
        return bool(status.runs_started) and status.result is None

    def _jobs(self, wanted: _Wanted, live: LiveManifest) -> list[_Step]:
        steps = []
        for name, item in wanted.jobs.items():
            old = live.jobs.get(name)
            if old is None:
                self._refuse_taken_name("job", name)
                starts = item.spec.start == "auto"
                action, details = "create", [
                    "starts now" if starts else "waits to be run"
                ]
            else:
                action = "update"
                details = [] if old.managed else ["managed by the manifest from now on"]
                if item.prepared is not None:
                    if edits := self._job_details(old, item.spec):
                        details += [*edits, "used by the next run"]
                    # Also what an open run waits for, unlike the rest.
                    details += _dependency_details(old.depends_on, item.spec)
                    details += _description_details(old.description, item.spec)
            if not details:
                continue
            run = (
                partial(self.orchestrator._manage_job, name)
                if item.prepared is None
                else partial(
                    self.orchestrator._accept,
                    item.prepared,
                    managed=True,
                    check_cycles=False,
                )
            )
            steps.append(_Step(Change("job", name, action, ", ".join(details)), run))
        return steps

    @staticmethod
    def _job_details(old: AcceptedJob, new: JobSpec) -> list[str]:
        """Tell what an edit changes, without configuration values."""
        details = []
        if new.template.agent_class is not old.agent_class:
            if old.declaration.base is not None:
                raise ManifestConflict(
                    f"job {old.name}: another agent would lose the settings made in "
                    "code"
                )
            details.append("agent changed")
        elif new.template is not old.source.template:
            details.append("config changed")
        if new.max_attempts != old.max_attempts:
            details.append(f"maxAttempts {old.max_attempts} -> {new.max_attempts}")
        if new.start != old.start:
            details.append(f"start {old.start} -> {new.start}")
        return details

    def _deployments(
        self,
        wanted: _Wanted,
        document: Mapping[str, object],
        now: Resources,
        live: LiveManifest,
    ) -> list[_Step]:
        steps = []
        for name, item in wanted.deployments.items():
            old = now.deployments.get(name)
            replicas = getattr(item.spec, "replicas")
            rollout = False
            if old is None:
                self._refuse_taken_name("deployment", name)
                action, details = "create", [f"replicas {replicas}"]
            else:
                lost = live.lost_refs[name] - _written_fields(document, name)
                reason = self._rollout_reason(old, item, name in live.bases)
                rollout = reason is not None
                action = "rollout" if rollout else "update"
                details = [reason] if reason is not None else []
                if old.replicas != replicas:
                    details.append(f"replicas {old.replicas} -> {replicas}")
                details += _dependency_details(old.depends_on, item.spec)
                details += _description_details(old.description, item.spec)
                assert item.declaration is not None
                if not rollout and (
                    _sources(old.declaration, lost) != _sources(item.declaration, lost)
                ):
                    details.append("config source changed")
            if not details:
                continue

            def run(name=name, item=item, rollout=rollout) -> None:
                # The document has no cycle, but this change alone may form one
                # with those that are still to come.
                self.orchestrator._accept(item, check_cycles=False)
                if rollout:
                    self.orchestrator.rollout(name)

            change = Change("deployment", name, action, ", ".join(details))
            steps.append(_Step(change, run))
        return steps

    @staticmethod
    def _rollout_reason(
        old: AcceptedDeployment, new: PreparedSpec, keeps_settings: bool
    ) -> str | None:
        if old.template_key != new.template_key:
            agent_class = new.spec.template.agent_class
            if old.agent_class is agent_class:
                return "config changed"
            if keeps_settings:
                raise ManifestConflict(
                    f"deployment {old.name}: another agent would lose the settings "
                    "made in code"
                )
            return "agent changed"
        # Code can apply a template and leave the replicas on the previous one.
        return "replicas on an older revision" if old.outdated else None

    def _services(self, wanted: _Wanted, now: Resources) -> list[_Step]:
        steps = []
        for name, spec in wanted.services.items():
            old = now.services.get(name)
            if old == spec:
                continue
            change = (
                Change("service", name, "create")
                if old is None
                else Change(
                    "service",
                    name,
                    "update",
                    f"workload {old.workload} -> {spec.workload}",
                )
            )
            run = partial(self.orchestrator.apply_service, spec)
            steps.append(_Step(change, run))
        return steps

    def _set_route(self, path: str, route: RouteSpec | None) -> None:
        """Replace, add or remove one Route, keeping the others in their order."""
        gateway = self.orchestrator.config.gateway
        assert gateway is not None
        routes = list(gateway.routes)
        position = next(
            (index for index, item in enumerate(routes) if item.path == path),
            len(routes),
        )
        routes[position : position + 1] = [] if route is None else [route]
        self.orchestrator.replace_routes(tuple(routes))

    def _routes(self, wanted: _Wanted, now: Resources) -> list[_Step]:
        current = {route.path: route for route in now.routes if route.path is not None}
        steps = []
        for path, route in wanted.routes.items():
            old = current.get(path)
            if old == route:
                continue
            details = []
            if old is not None and old.service != route.service:
                details.append(f"service {old.service} -> {route.service}")
            if old is not None and replace(old, service=route.service) != route:
                details.append("capabilities changed")
            action = "create" if old is None else "update"
            change = Change("route", path, action, ", ".join(details))
            steps.append(_Step(change, partial(self._set_route, path, route)))
        return steps

    @staticmethod
    def _expressible(
        wanted: _Wanted, now: Resources, live: LiveManifest
    ) -> tuple[list[str], list[str]]:
        """Name the Services and the Routes in force the document should list.

        They are those of the live document, and those a new Deployment or Service
        makes expressible: they would be missing only from the next apply.
        """
        document: dict = dict(live.document)
        listed_routes = {
            route["path"] for route in document.get("gateway", {}).get("routes", ())
        }
        classes = {
            **{name: item.agent_class for name, item in now.deployments.items()},
            **{
                name: item.spec.template.agent_class
                for name, item in wanted.deployments.items()
            },
        }
        targets = {name: spec.workload for name, spec in now.services.items()}
        listed = {name: item for name, item in targets.items() if item in classes}
        after = {**listed, **{n: spec.workload for n, spec in wanted.services.items()}}
        routes = [
            str(route.path)
            for route in now.routes
            if route.path in listed_routes
            or can_express(route, listed, classes)
            or can_express(route, after, classes)
        ]
        return list(listed), routes

    def _removals(
        self, wanted: _Wanted, now: Resources, live: LiveManifest
    ) -> list[_Step]:
        """Remove what the document no longer has, users before what they use."""
        engine = self.orchestrator
        document: dict = dict(live.document)
        services, routes = self._expressible(wanted, now, live)
        groups: tuple[tuple[str, list[str], Mapping, Callable[[str], object]], ...] = (
            (
                "job",
                list(document.get("jobs", ())),
                wanted.jobs,
                engine.remove,
            ),
            (
                "route",
                routes,
                wanted.routes,
                lambda path: self._set_route(path, None),
            ),
            (
                "service",
                services,
                wanted.services,
                engine.remove_service,
            ),
            (
                "deployment",
                list(document["deployments"]),
                wanted.deployments,
                engine.remove,
            ),
            (
                "configMap",
                list(document.get("configMaps", ())),
                wanted.config_maps,
                engine.remove_config_map,
            ),
        )
        return [
            _Step(Change(kind, name, "delete", detail), partial(run, name))
            for kind, present, kept, run in groups
            for name in present
            if name not in kept
            for detail in (self._removal_detail(kind, name),)
        ]

    def _removal_detail(self, kind: str, name: str) -> str:
        stops = kind == "job" and self._has_open_run(name)
        return "stops the current run" if stops else ""


def runtime_of(orchestrator: Orchestrator) -> ManifestRuntime:
    """Return the runtime of an orchestrator, creating the one of a program."""
    with orchestrator._resources_lock:
        if orchestrator.manifest_runtime is None:
            orchestrator.manifest_runtime = ManifestRuntime(orchestrator)
        return orchestrator.manifest_runtime
