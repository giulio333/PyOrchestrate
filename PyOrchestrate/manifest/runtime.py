"""Apply a changed manifest to the orchestrator that is already running it."""

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial
from threading import Lock

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator
from PyOrchestrate.core.workloads.config_map import (
    AcceptedConfigMap,
    ConfigMapSnapshot,
    ConfigMapSpec,
    PreparedConfigMap,
    prepare_config_map,
)
from PyOrchestrate.core.workloads.spec import DeploymentSpec, prepare_spec
from PyOrchestrate.manifest.catalog import describe_agents
from PyOrchestrate.manifest.compiler import (
    CompiledManifest,
    _describe,
    compile_manifest,
)
from PyOrchestrate.manifest.yaml_loader import ManifestError
from PyOrchestrate.web_interface.gateway_routes import RouteSpec


@dataclass(frozen=True)
class Change:
    """One difference between the manifest and the running orchestrator."""

    kind: str
    """``orchestrator``, ``configMap``, ``deployment``, ``service`` or ``route``."""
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
    """Counts the manifests that changed something, starting from 1."""
    changes: tuple[Change, ...]
    """The differences, in the order they are applied."""
    dry_run: bool
    """Whether the changes were only computed."""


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
class _Deployment:
    spec: DeploymentSpec
    template_key: tuple[object, ...]
    """The resolved template: equal keys need no rollout."""


@dataclass
class _Resources:
    """What a manifest asks for, by name; the runtime keeps one as applied."""

    max_workers: int
    config_maps: dict[str, tuple[ConfigMapSpec, PreparedConfigMap]]
    deployments: dict[str, _Deployment]
    services: dict[str, ServiceSpec]
    routes: dict[str, RouteSpec]


@dataclass(frozen=True)
class _Current:
    """Replaced as a whole, so a reader never mixes two applies."""

    generation: int
    document: Mapping[str, object]
    incomplete: bool = False


@dataclass(frozen=True)
class _Step:
    change: Change
    run: Callable[[], None]
    """Changes the orchestrator, then records the resource as applied."""


def _resources(manifest: CompiledManifest) -> _Resources:
    maps = {
        spec.name: (spec, prepare_config_map(spec)) for spec in manifest.config_maps
    }
    accepted = {
        name: AcceptedConfigMap(prepared, ConfigMapSnapshot(name, 1, tuple(spec.data)))
        for name, (spec, prepared) in maps.items()
    }
    deployments = {}
    for spec in manifest.deployments:
        try:
            key = prepare_spec(spec, config_maps=accepted).template_key
        except Exception as error:  # A validator that refuses only at times.
            raise ManifestError(
                f"deployments.{spec.name}: {_describe(error)}"
            ) from error
        deployments[spec.name] = _Deployment(spec, key)
    routes = manifest.gateway.routes if manifest.gateway else ()
    return _Resources(
        manifest.max_workers,
        maps,
        deployments,
        {spec.name: spec for spec in manifest.services},
        {str(route.path): route for route in routes},
    )


def _restart_fields(old: CompiledManifest, new: CompiledManifest) -> list[str]:
    """Name the fields that differ and are only read at startup."""
    fields = []
    if (old.gateway is None) != (new.gateway is None):
        fields.append("gateway")
    elif old.gateway and new.gateway and old.gateway.port != new.gateway.port:
        fields.append("gateway.port")
    if old.commands != new.commands:
        fields.append("orchestrator.commands")
    return fields


class ManifestRuntime:
    """Keeps a running orchestrator in line with its manifest.

    The manifest is the complete desired state: applying it gives the same
    resources as starting from it. Agent code is not reloaded.
    """

    def __init__(
        self,
        orchestrator: Orchestrator,
        manifest: CompiledManifest,
        agents: Mapping[str, type[AgentProtocol]],
    ) -> None:
        """Take over an orchestrator that already runs ``manifest``.

        Args:
            orchestrator: The orchestrator, with every resource applied.
            manifest: The manifest it was started from.
            agents: The agent classes a manifest may name.
        """
        self.orchestrator = orchestrator
        self._current = _Current(1, manifest.document)
        self._manifest = manifest
        self._agents = agents
        self._applied = _resources(manifest)
        self._lock = Lock()

    @property
    def generation(self) -> int:
        """Counts the manifests that changed something, starting from 1."""
        return self._current.generation

    def describe(self) -> dict[str, object]:
        """Return the running manifest as plain data, with its values.

        Returns:
            ``generation``; ``document``, the last manifest applied completely;
            ``incomplete``, whether a later apply stopped halfway; ``agents``,
            the classes a manifest may name, as ``describe_agents`` lists them.
        """
        current = self._current
        return {
            "generation": current.generation,
            "incomplete": current.incomplete,
            "document": deepcopy(dict(current.document)),
            "agents": describe_agents(self._agents),
        }

    def apply(
        self,
        document: Mapping[str, object],
        *,
        dry_run: bool = False,
        prune: bool = False,
        expected_generation: int | None = None,
    ) -> ApplyResult:
        """Bring the orchestrator to the state a manifest describes.

        Everything is checked before the first change. The call returns when the
        changes are accepted: replicas are replaced in the background.

        Args:
            document: The complete manifest as plain data.
            dry_run: Compute the changes without applying them. A manifest that
                could not be applied is still refused.
            prune: Allow removing the resources missing from the document.
            expected_generation: Refuse to apply over any other generation.

        Returns:
            The changes and the resulting generation, which grows by one when
            something changed.

        Raises:
            ManifestConflict: If resources would be removed without ``prune``, a
                changed field needs a restart, a removed Deployment with a name in
                the document is still stopping, the generation is another one, or
                another call is in progress. Nothing has changed.
            ManifestError: If the document is invalid. Nothing has changed.
            ManifestApplyError: If the orchestrator refused a change, for example
                because it is shutting down. Apply the manifest again to finish.
        """
        if not self._lock.acquire(blocking=False):
            raise ManifestConflict("another apply is in progress")
        try:
            if expected_generation not in (None, self.generation):
                raise ManifestConflict(
                    f"the generation is {self.generation}, not {expected_generation}"
                )
            manifest = compile_manifest(document, self._agents)
            steps = self._plan(manifest, prune)
            if not dry_run:
                self._run(steps)
                self._current = _Current(
                    self.generation + bool(steps), manifest.document
                )
            changes = tuple(step.change for step in steps)
            return ApplyResult(self.generation, changes, dry_run)
        finally:
            self._lock.release()

    def _plan(self, manifest: CompiledManifest, prune: bool) -> list[_Step]:
        if fields := _restart_fields(self._manifest, manifest):
            raise ManifestConflict(
                f"these fields only change with a restart: {', '.join(fields)}"
            )
        new = _resources(manifest)
        removals = self._removals(new)
        if removals and not prune:
            names = ", ".join(f"{s.change.kind} {s.change.name}" for s in removals)
            raise ManifestConflict(f"removing resources requires prune: {names}")
        resize = self._resize(new.max_workers)
        grows = new.max_workers > self._applied.max_workers
        return [
            *(resize if grows else ()),
            *self._config_maps(new),
            *self._deployments(new),
            *self._services(new),
            *self._routes(new),
            *removals,
            *(() if grows else resize),
        ]

    def _run(self, steps: list[_Step]) -> None:
        done: list[Change] = []
        for step in steps:
            try:
                step.run()
            except Exception as error:
                if done:
                    self._current = replace(
                        self._current, generation=self.generation + 1, incomplete=True
                    )
                closed = self.orchestrator._controller.closed.is_set()
                reason = (
                    "the orchestrator is shutting down" if closed else _describe(error)
                )
                raise ManifestApplyError(step.change, reason, tuple(done)) from error
            done.append(step.change)

    def _resize(self, max_workers: int) -> list[_Step]:
        old = self._applied.max_workers
        if max_workers == old:
            return []

        def run() -> None:
            self.orchestrator.resize(max_workers)
            self._applied.max_workers = max_workers

        detail = f"{old} -> {max_workers}"
        return [_Step(Change("orchestrator", "maxWorkers", "update", detail), run)]

    def _config_maps(self, new: _Resources) -> list[_Step]:
        applied = self._applied.config_maps
        steps = []
        for name, (spec, prepared) in new.config_maps.items():
            if name in applied and applied[name][1] == prepared:
                continue

            def run(name=name, spec=spec, prepared=prepared) -> None:
                self.orchestrator.apply_config_map(spec)
                applied[name] = spec, prepared

            action = "update" if name in applied else "create"
            steps.append(_Step(Change("configMap", name, action), run))
        return steps

    def _deployments(self, new: _Resources) -> list[_Step]:
        applied = self._applied.deployments
        running = {
            item.name: item.desired_replicas for item in self.orchestrator.workloads()
        }
        steps = []
        for name, item in new.deployments.items():
            old = applied.get(name)
            if old is None and name in running:
                raise ManifestConflict(
                    f"deployment {name} was removed and is still stopping; try again"
                )
            replicas = item.spec.replicas
            details = []
            rollout = old is not None and old.template_key != item.template_key
            if old is None:
                action, details = "create", [f"replicas {replicas}"]
            else:
                action = "rollout" if rollout else "update"
                if rollout:
                    same_agent = old.template_key[0] is item.template_key[0]
                    details.append(f"{'config' if same_agent else 'agent'} changed")
                if running.get(name) != replicas:
                    details.append(f"replicas {running.get(name)} -> {replicas}")
            if not details:
                continue

            def run(name=name, item=item, rollout=rollout) -> None:
                self.orchestrator.apply(item.spec)
                if rollout:
                    self.orchestrator.rollout(name)
                applied[name] = item

            change = Change("deployment", name, action, ", ".join(details))
            steps.append(_Step(change, run))
        return steps

    def _services(self, new: _Resources) -> list[_Step]:
        applied = self._applied.services
        steps = []
        for name, spec in new.services.items():
            old = applied.get(name)
            if old == spec:
                continue

            def run(name=name, spec=spec) -> None:
                self.orchestrator.apply_service(spec)
                applied[name] = spec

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
            steps.append(_Step(change, run))
        return steps

    def _set_routes(self, routes: dict[str, RouteSpec]) -> None:
        self.orchestrator.replace_routes(tuple(routes.values()))
        self._applied.routes = routes

    def _routes(self, new: _Resources) -> list[_Step]:
        steps = []
        for path, route in new.routes.items():
            old = self._applied.routes.get(path)
            if old == route:
                continue

            def run(path=path, route=route) -> None:
                self._set_routes({**self._applied.routes, path: route})

            details = []
            if old is not None and old.service != route.service:
                details.append(f"service {old.service} -> {route.service}")
            if old is not None and old.capabilities != route.capabilities:
                details.append("capabilities changed")
            action = "create" if old is None else "update"
            steps.append(_Step(Change("route", path, action, ", ".join(details)), run))
        return steps

    def _removals(self, new: _Resources) -> list[_Step]:
        """Remove what the document no longer has, users before what they use."""
        engine, applied = self.orchestrator, self._applied

        def remove_route(path: str) -> None:
            routes = dict(applied.routes)
            del routes[path]
            self._set_routes(routes)

        def remove_service(name: str) -> None:
            engine.remove_service(name)
            del applied.services[name]

        def remove_deployment(name: str) -> None:
            engine.remove(name)
            del applied.deployments[name]

        def remove_config_map(name: str) -> None:
            engine.remove_config_map(name)
            del applied.config_maps[name]

        groups: tuple[tuple[str, dict, dict, Callable[[str], None]], ...] = (
            ("route", applied.routes, new.routes, remove_route),
            ("service", applied.services, new.services, remove_service),
            ("deployment", applied.deployments, new.deployments, remove_deployment),
            ("configMap", applied.config_maps, new.config_maps, remove_config_map),
        )
        return [
            _Step(Change(kind, name, "delete"), partial(run, name))
            for kind, old, wanted, run in groups
            for name in old
            if name not in wanted
        ]
