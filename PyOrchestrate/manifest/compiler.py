"""Translate manifest data into the specs the orchestrator already accepts."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, get_args

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.core.capabilities import collect_capabilities
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator
from PyOrchestrate.core.permissions import CLIENTS, CommandPermissions
from PyOrchestrate.core.utilities.validation import ConfigValidationError
from PyOrchestrate.core.workloads.config_map import (
    ConfigMapRef,
    ConfigMapSpec,
    ConfigValue,
    PreparedConfigMap,
    prepare_config_map,
    validate_label,
)
from PyOrchestrate.core.workloads.dependencies import describe_cycle, find_cycle
from PyOrchestrate.core.workloads.spec import (
    AgentTemplate,
    Declaration,
    DeploymentSpec,
    JobSpec,
    JobStart,
    PreparedSpec,
    WorkloadSpec,
    config_from_values,
    has_defaults,
    prepare_spec,
    same_values,
)
from PyOrchestrate.manifest.yaml_loader import ManifestError
from PyOrchestrate.web_interface.gateway_routes import (
    GatewayConfig,
    RouteSpec,
    RouteTable,
)

if TYPE_CHECKING:
    from PyOrchestrate.core.workloads.state import AcceptedJob
    from PyOrchestrate.manifest.projection import LiveManifest

_ENGINE = "PyOrchestrate.core.workloads."
LOG_LEVELS: tuple[str, ...] = get_args(LoggerConfig.__annotations__["level"])
_DEFAULT_ALLOW = "production"


@dataclass(frozen=True)
class CommandsConfig:
    """The command interface of a manifest, on ``127.0.0.1``."""

    port: int = 5555
    allow: str | Mapping[str, str] = _DEFAULT_ALLOW
    """The preset of what the clients may do, or one for each client that is named."""

    def permissions(self) -> str | dict[str, str]:
        """Return the value of ``allowed_commands`` that says the same.

        To a ``cli`` that is not named, the orchestrator would allow everything.
        """
        if isinstance(self.allow, str):
            return self.allow
        return {"cli": _DEFAULT_ALLOW, **self.allow}

    def described(self) -> str:
        """Return what is allowed on one line, as it was written."""
        if isinstance(self.allow, str):
            return self.allow
        named = [client for client in CLIENTS if client in self.allow]
        return ", ".join(f"{client}: {self.allow[client]}" for client in named)


@dataclass(frozen=True)
class CompiledManifest:
    """Validated specs, in the form the Python SDK takes them."""

    config_maps: tuple[ConfigMapSpec, ...]
    deployments: tuple[DeploymentSpec, ...]
    services: tuple[ServiceSpec, ...]
    max_workers: int
    gateway: GatewayConfig | None
    commands: CommandsConfig | None = None
    jobs: tuple[JobSpec, ...] = ()
    declared_jobs: Mapping[str, Declaration] = field(default_factory=dict)
    """What the manifest writes of each Job, for an orchestrator to read it back."""
    logger: LoggerConfig | None = None
    """The orchestrator's own logger; None if the manifest does not set it."""
    logs_collect_level: str | None = None
    """Lowest level collected of what the agents write; None if not set."""


@dataclass(frozen=True)
class _CompiledJob:
    spec: JobSpec
    prepared: PreparedSpec | None
    """None for a Job that is already there and declared the same."""


@dataclass(frozen=True)
class _Compiled:
    """A manifest, with its resources already prepared for the orchestrator."""

    manifest: CompiledManifest
    config_maps: Mapping[str, PreparedConfigMap]
    deployments: Mapping[str, PreparedSpec]
    jobs: Mapping[str, _CompiledJob]


def _fields(
    value: object,
    path: str,
    required: Collection[str] = (),
    optional: Collection[str] = (),
) -> Mapping[str, object]:
    """Check a mapping with a fixed set of keys."""
    if not isinstance(value, Mapping):
        raise ManifestError(f"{path or 'manifest'}: must be a mapping")
    prefix = f"{path}." if path else ""
    for key in value:
        if key not in required and key not in optional:
            raise ManifestError(f"{prefix}{key}: unknown field")
    for key in required:
        if key not in value:
            raise ManifestError(f"{prefix}{key}: required field is missing")
    return value


def _resources(value: object, path: str) -> Mapping[str, object]:
    """Check a mapping keyed by resource names."""
    if not isinstance(value, Mapping):
        raise ManifestError(f"{path}: must be a mapping")
    for name in value:
        try:
            validate_label(name, "name")
        except ValueError as error:
            raise ManifestError(f"{path}.{name}: {error}") from error
    return value


def _integer(value: object, path: str, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise ManifestError(f"{path}: must be an integer >= {minimum}")
    return value


def _string(value: object, path: str) -> str:
    if not isinstance(value, str):
        raise ManifestError(f"{path}: must be a string")
    return value


def _items(value: object, path: str) -> list[object]:
    if not isinstance(value, list) or not value:
        raise ManifestError(f"{path}: must be a nonempty list")
    return value


def _level(value: object, path: str) -> str:
    level = _string(value, path)
    if level not in LOG_LEVELS:
        raise ManifestError(f"{path}: must be one of {', '.join(LOG_LEVELS)}")
    return level


def _logs(value: object) -> str:
    path = "orchestrator.logs"
    entry = _fields(value, path, optional=("collectLevel",))
    default = Orchestrator.Config.logs_collect_level
    return _level(entry.get("collectLevel", default), f"{path}.collectLevel")


def _logger(value: object) -> LoggerConfig:
    path = "orchestrator.logger"
    entry = _fields(value, path, optional=("level", "filename"))
    level = _level(entry.get("level", LoggerConfig.level), f"{path}.level")
    filename = LoggerConfig.filename
    if "filename" in entry:
        filename = _string(entry["filename"], f"{path}.filename")
        if not filename:
            raise ManifestError(f"{path}.filename: must not be empty")
    return LoggerConfig(level, filename)  # type: ignore[arg-type]


def _commands(value: object) -> CommandsConfig:
    path = "orchestrator.commands"
    entry = _fields(value, path, optional=("port", "allow"))
    port = _integer(entry.get("port", CommandsConfig.port), f"{path}.port", 1)
    if port > 65535:
        raise ManifestError(f"{path}.port: must be at most 65535")
    allow, path = entry.get("allow", _DEFAULT_ALLOW), f"{path}.allow"
    if not isinstance(allow, Mapping):
        return CommandsConfig(port, _preset(allow, path))
    if not allow:
        raise ManifestError(f"{path}: names no client")
    named = _fields(allow, path, optional=CLIENTS)
    return CommandsConfig(
        port,
        {client: _preset(value, f"{path}.{client}") for client, value in named.items()},
    )


def _preset(value: object, path: str) -> str:
    name = _string(value, path).lower()
    try:
        CommandPermissions.get_preset(name)
    except ValueError as error:
        raise ManifestError(f"{path}: {error}") from error
    return name


def _describe(error: Exception) -> str:
    """Explain a rejected template without repeating a configuration value.

    The engine's own messages name fields and types only. A Config validator
    is user code, and its text may quote the value it refused.
    """
    if isinstance(error.__cause__, ConfigValidationError):
        fields = ", ".join(str(r.field) for r in error.__cause__.results)
        return f"Config validation failed for: {fields}"
    trace = error.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    origin = trace.tb_frame.f_globals.get("__name__", "") if trace else ""
    if isinstance(error, ValueError) and origin.startswith(_ENGINE):
        return str(error)
    return f"Config validation raised {type(error).__name__}"


def _config_maps(value: object) -> dict[str, tuple[ConfigMapSpec, PreparedConfigMap]]:
    maps = {}
    for name, data in _resources(value, "configMaps").items():
        path = f"configMaps.{name}"
        if not isinstance(data, Mapping):
            raise ManifestError(f"{path}: must be a mapping")
        spec = ConfigMapSpec(name, data)
        try:
            maps[name] = spec, prepare_config_map(spec)
        except ValueError as error:
            raise ManifestError(f"{path}: {error}") from error
    return maps


def _config_values(value: object, path: str) -> dict[str, ConfigValue]:
    """Check that the settings written for a workload are finite JSON data."""
    values: dict[str, Any] = dict(_resources(value, path))
    try:
        prepare_config_map(ConfigMapSpec("config", values))
    except ValueError as error:
        raise ManifestError(f"{path}: {error}") from error
    return values


def _config_refs(value: object, path: str) -> dict[str, ConfigMapRef]:
    refs = {}
    for field, ref in _resources(value, path).items():
        entry = _fields(ref, f"{path}.{field}", ("configMap",), ("key",))
        refs[field] = ConfigMapRef(
            _string(entry["configMap"], f"{path}.{field}.configMap"),
            _string(entry.get("key", field), f"{path}.{field}.key"),
        )
    return refs


def _full_names(
    agents: Mapping[str, type[AgentProtocol]],
) -> dict[str, type[AgentProtocol]]:
    """Return the classes by ``module.Class``, without the names that two share."""
    found: dict[str, set[type[AgentProtocol]]] = {}
    for cls in agents.values():
        found.setdefault(f"{cls.__module__}.{cls.__qualname__}", set()).add(cls)
    return {name: next(iter(cls)) for name, cls in found.items() if len(cls) == 1}


def _template(
    entry: Mapping[str, object],
    path: str,
    agents: Mapping[str, type[AgentProtocol]],
    base: AgentTemplate | None,
    opaque: bool,
) -> AgentTemplate:
    """Build what a Deployment or a Job runs from ``agent`` and its settings.

    Args:
        entry: The workload in the document.
        path: Where it is.
        agents: The agent classes the manifest may name.
        base: The settings made in code to keep, for the same agent class.
        opaque: Whether that Config takes no value from a document.
    """
    agent = _string(entry["agent"], f"{path}.agent")
    # The full name of a class is the same whatever other classes there are.
    agent_class = agents.get(agent) or _full_names(agents).get(agent)
    if agent_class is None:
        known = ", ".join(sorted(agents))
        raise ManifestError(f"{path}.agent: unknown agent {agent!r} (known: {known})")
    values = _config_values(entry.get("config", {}), f"{path}.config")
    refs = _config_refs(entry.get("configRefs", {}), f"{path}.configRefs")
    for field in refs:
        if field in values:
            raise ManifestError(f"{path}.configRefs.{field}: already set in config")
    if base is None or base.agent_class is not agent_class:
        base, opaque = AgentTemplate(agent_class), False
    if values and (opaque or not has_defaults(getattr(agent_class, "Config"))):
        raise ManifestError(
            f"{path}.config: this Config cannot be built from its defaults, so it "
            "can only be set in code"
        )
    try:
        config = base.config
        if values:
            config = config_from_values(agent_class, values, config)
        return replace(base, config=config, config_refs=refs or None)
    except Exception as error:
        raise ManifestError(f"{path}: {_describe(error)}") from error


def _prepare(
    spec: WorkloadSpec, path: str, maps: Mapping[str, PreparedConfigMap]
) -> PreparedSpec:
    try:
        return prepare_spec(spec, config_maps=maps)
    except Exception as error:
        raise ManifestError(f"{path}: {_describe(error)}") from error


def _deployment(
    name: str,
    value: object,
    agents: Mapping[str, type[AgentProtocol]],
    maps: Mapping[str, PreparedConfigMap],
    base: AgentTemplate | None,
    opaque: bool,
) -> tuple[DeploymentSpec, PreparedSpec]:
    path = f"deployments.{name}"
    entry = _fields(
        value,
        path,
        ("agent", "replicas"),
        ("config", "configRefs", "dependsOn", "description"),
    )
    template = _template(entry, path, agents, base, opaque)
    replicas = _integer(entry["replicas"], f"{path}.replicas", 0)
    spec = DeploymentSpec(
        name,
        template,
        replicas,
        _depends_on(entry, path),
        description=_description(entry, path),
    )
    return spec, _prepare(spec, path, maps)


def _description(entry: Mapping[str, object], path: str) -> str | None:
    """Read what a workload is for, without the newline a YAML block ends with."""
    if "description" not in entry:
        return None
    where = f"{path}.description"
    text = _string(entry["description"], where).strip()
    if not text:
        raise ManifestError(f"{where}: must not be empty")
    return text


def _depends_on(entry: Mapping[str, object], path: str) -> tuple[str, ...]:
    """Read the names of the workloads an entry waits for, each of them once."""
    where = f"{path}.dependsOn"
    names = entry.get("dependsOn", [])
    if not isinstance(names, list):
        raise ManifestError(f"{where}: must be a list")
    return tuple(dict.fromkeys(_string(name, where) for name in names))


def _check_dependencies(
    dependencies: Mapping[str, tuple[str, ...]],
    jobs: Collection[str],
    running: "LiveManifest | None",
) -> None:
    """Refuse names that lead nowhere, and cycles.

    Args:
        dependencies: What each workload of the document waits for.
        jobs: The names in it that are Jobs.
        running: The manifest in force. The Jobs that only code applied are not in
            the document, and stay.
    """
    in_code = {
        name: job.depends_on
        for name, job in (running.jobs if running is not None else {}).items()
        if not job.managed and name not in dependencies
    }
    graph = {**in_code, **dependencies}
    for name, names in dependencies.items():
        path = f"{'jobs' if name in jobs else 'deployments'}.{name}.dependsOn"
        for needed in names:
            if needed not in graph:
                raise ManifestError(f"{path}: unknown workload {needed!r}")
        cycle = find_cycle(name, graph)
        if cycle is not None:
            raise ManifestError(f"{path}: {describe_cycle(cycle)}")


def _declared(
    found: Declaration, values: Mapping[str, ConfigValue], old: "AcceptedJob | None"
) -> Declaration:
    """Return the declaration of a Job whose entry has these values.

    Args:
        found: What its Config tells when it is taken apart.
        values: The settings of the entry.
        old: The Job it takes the place of, which may have settings made in code.
    """
    if not found.opaque or not values:
        return replace(found, values=values)
    # It computes a field from others, and cannot be told apart from them. It was
    # built from these values, and can be again.
    code = {
        name: text
        for name, text in (old.declaration.code_only if old else {}).items()
        if name not in values and name not in found.refs
    }
    base = old.declaration.base if old else None
    return Declaration(values, found.refs, code, base)


def _start(value: object, path: str) -> JobStart:
    for start in get_args(JobStart):
        if value == start:
            return start
    raise ManifestError(f"{path}: must be auto or manual")


def _job(
    name: str,
    value: object,
    agents: Mapping[str, type[AgentProtocol]],
    maps: Mapping[str, PreparedConfigMap],
    running: "LiveManifest | None",
) -> _CompiledJob:
    path = f"jobs.{name}"
    entry = _fields(
        value,
        path,
        ("agent",),
        ("config", "configRefs", "maxAttempts", "start", "dependsOn", "description"),
    )
    old = running.jobs.get(name) if running is not None else None
    base, opaque = (
        (old.declaration.base, old.declaration.opaque)
        if old is not None
        else (None, False)
    )
    template = _template(entry, path, agents, base, opaque)
    attempts = _integer(entry.get("maxAttempts", 1), f"{path}.maxAttempts", 1)
    start = _start(entry.get("start", "auto"), f"{path}.start")
    depends_on = _depends_on(entry, path)
    description = _description(entry, path)
    # What the entry says, never worked out from the Config: a default may be the date.
    values = _config_values(entry.get("config", {}), f"{path}.config")
    refs = dict(template.config_refs or {})
    if (
        old is None
        or running is None
        or old.agent_class is not template.agent_class
        or old.declaration.refs != refs
        or not same_values(old.declaration.values, values)
    ):
        spec = JobSpec(
            name, template, attempts, start, depends_on, description=description
        )
        ready = _prepare(spec, path, maps)
        assert ready.declaration is not None
        return _CompiledJob(
            spec, replace(ready, declaration=_declared(ready.declaration, values, old))
        )
    # As applied: built again it may count as edited without being so.
    spec = replace(
        old.source,
        max_attempts=attempts,
        start=start,
        depends_on=depends_on,
        description=description,
    )
    if (attempts, start, depends_on, description) != (
        old.max_attempts,
        old.start,
        old.depends_on,
        old.description,
    ):
        ready = _prepare(spec, path, maps)
        return _CompiledJob(spec, replace(ready, declaration=old.declaration))
    # What is wrong with a Job already must not block the other changes.
    used = {ref.name for ref in old.declaration.refs.values()}
    if any(maps.get(item) != running.config_maps.get(item) for item in used):
        _prepare(spec, path, maps)
    return _CompiledJob(spec, None)


def _services(
    value: object, deployments: Mapping[str, DeploymentSpec]
) -> dict[str, ServiceSpec]:
    services = {}
    for name, item in _resources(value, "services").items():
        path = f"services.{name}"
        entry = _fields(item, path, ("workload",))
        workload = _string(entry["workload"], f"{path}.workload")
        if workload not in deployments:
            raise ManifestError(f"{path}.workload: no Deployment named {workload!r}")
        services[name] = ServiceSpec(name, workload)
    return services


def _route(
    value: object,
    path: str,
    services: Mapping[str, ServiceSpec],
    deployments: Mapping[str, DeploymentSpec],
) -> RouteSpec:
    entry = _fields(value, path, ("path", "service", "capabilities"))
    service = _string(entry["service"], f"{path}.service")
    if service not in services:
        raise ManifestError(f"{path}.service: no Service named {service!r}")
    where = f"{path}.capabilities"
    names = tuple(_string(item, where) for item in _items(entry["capabilities"], where))
    template = deployments[services[service].workload].template
    declared = collect_capabilities(template.agent_class)
    for name in names:
        if name not in declared:
            raise ManifestError(f"{where}: {name!r} is not declared by the agent")
        if declared[name].side_effects:
            raise ManifestError(f"{where}: {name!r} has side effects")
    route = RouteSpec(
        service=service,
        path=_string(entry["path"], f"{path}.path"),
        capabilities=names,
    )
    try:
        RouteTable((route,))
    except ValueError as error:
        raise ManifestError(f"{path}: {error}") from error
    return route


def _gateway(
    value: object,
    services: Mapping[str, ServiceSpec],
    deployments: Mapping[str, DeploymentSpec],
) -> GatewayConfig:
    entry = _fields(value, "gateway", ("routes",), ("port",))
    routes: dict[str | None, RouteSpec] = {}
    for index, item in enumerate(_items(entry["routes"], "gateway.routes")):
        path = f"gateway.routes[{index}]"
        route = _route(item, path, services, deployments)
        if route.path in routes:
            raise ManifestError(f"{path}.path: duplicate path {route.path!r}")
        routes[route.path] = route
    port = _integer(entry.get("port", GatewayConfig.port), "gateway.port", 0)
    try:
        return GatewayConfig(routes=tuple(routes.values()), port=port)
    except ValueError as error:
        raise ManifestError(f"gateway.port: {error}") from error


def _check_capacity(
    deployments: Mapping[str, DeploymentSpec],
    jobs: Collection[str],
    max_workers: int,
    running: "LiveManifest | None",
) -> None:
    """Refuse a manifest that could not start, unless it already runs like that."""
    replicas = sum(spec.replicas for spec in deployments.values())
    now: dict[str, Any] = dict(running.document) if running is not None else {}
    if not (deployments or jobs) and (not now or now["deployments"] or now.get("jobs")):
        raise ManifestError("deployments: at least one Deployment or Job is required")
    if replicas > max_workers:
        # The extra replicas would wait for a worker slot that never frees up.
        if now and (replicas, max_workers) == (
            sum(item["replicas"] for item in now["deployments"].values()),
            now["orchestrator"]["maxWorkers"],
        ):
            return
        raise ManifestError(
            f"deployments: {replicas} replicas in total exceed "
            f"orchestrator.maxWorkers ({max_workers})"
        )
    if jobs and replicas == max_workers and running is None:
        raise ManifestError(
            f"jobs: the replicas take all the worker slots ({max_workers}), "
            "so no Job could start"
        )


def compile_manifest(
    document: Mapping[str, object],
    agents: Mapping[str, type[AgentProtocol]],
    *,
    running: "LiveManifest | None" = None,
) -> CompiledManifest:
    """Validate a version 1 manifest and build the specs it describes.

    Every resource is checked before anything is returned, with the validators
    the orchestrator applies at admission. No agent, orchestrator or listener
    is created, but the agents' Config validators do run.

    Args:
        document: The manifest as plain data, such as the result of
            ``load_manifest``.
        agents: The agent classes the manifest may name.
        running: What the orchestrator to change is running. Its Deployments and
            Jobs keep the settings made in code, and it may keep limits it already
            exceeds.

    Returns:
        The specs, ready to be applied to an orchestrator.

    Raises:
        ManifestError: At the first invalid resource. The message starts with
            its path in the document and leaves configuration values out.
    """
    return _compile(document, agents, running).manifest


def _compile(
    document: Mapping[str, object],
    agents: Mapping[str, type[AgentProtocol]],
    running: "LiveManifest | None" = None,
) -> _Compiled:
    """Do the work of ``compile_manifest``, and keep what it prepared."""
    root = _fields(
        document,
        "",
        ("version",),
        ("orchestrator", "configMaps", "deployments", "jobs", "services", "gateway"),
    )
    if type(root["version"]) is not int or root["version"] != 1:
        raise ManifestError("version: must be the integer 1")
    settings = _fields(
        root.get("orchestrator", {}),
        "orchestrator",
        optional=("maxWorkers", "commands", "logger", "logs"),
    )
    max_workers = _integer(
        settings.get("maxWorkers", Orchestrator.Config.max_workers),
        "orchestrator.maxWorkers",
        1,
    )
    commands = _commands(settings["commands"]) if "commands" in settings else None
    logger = _logger(settings["logger"]) if "logger" in settings else None
    collect = _logs(settings["logs"]) if "logs" in settings else None
    maps = _config_maps(root.get("configMaps", {}))
    prepared = {name: item for name, (_, item) in maps.items()}
    bases = running.bases if running is not None else {}
    opaque = running.opaque if running is not None else frozenset()
    compiled = {
        name: _deployment(
            name, value, agents, prepared, bases.get(name), name in opaque
        )
        for name, value in _resources(
            root.get("deployments", {}), "deployments"
        ).items()
    }
    deployments = {name: spec for name, (spec, _) in compiled.items()}
    jobs = {}
    for name, value in _resources(root.get("jobs", {}), "jobs").items():
        if name in deployments:
            raise ManifestError(f"jobs.{name}: a Deployment has this name")
        jobs[name] = _job(name, value, agents, prepared, running)
    dependencies = {name: spec.depends_on for name, spec in deployments.items()}
    dependencies.update({name: item.spec.depends_on for name, item in jobs.items()})
    _check_dependencies(dependencies, jobs, running)
    _check_capacity(deployments, jobs, max_workers, running)
    services = _services(root.get("services", {}), deployments)
    gateway = (
        _gateway(root["gateway"], services, deployments) if "gateway" in root else None
    )
    manifest = CompiledManifest(
        tuple(spec for spec, _ in maps.values()),
        tuple(deployments.values()),
        tuple(services.values()),
        max_workers,
        gateway,
        commands,
        tuple(item.spec for item in jobs.values()),
        {
            name: item.prepared.declaration
            for name, item in jobs.items()
            if item.prepared is not None and item.prepared.declaration is not None
        },
        logger,
        collect,
    )
    return _Compiled(
        manifest, prepared, {name: item for name, (_, item) in compiled.items()}, jobs
    )
