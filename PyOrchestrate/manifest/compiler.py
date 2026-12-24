"""Translate manifest data into the specs the orchestrator already accepts."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.capabilities import collect_capabilities
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator
from PyOrchestrate.core.utilities.command_handler import CommandPermissions
from PyOrchestrate.core.utilities.validation import ConfigValidationError
from PyOrchestrate.core.workloads.config_map import (
    ConfigMapRef,
    ConfigMapSpec,
    ConfigValue,
    PreparedConfigMap,
    prepare_config_map,
    validate_label,
)
from PyOrchestrate.core.workloads.spec import (
    AgentTemplate,
    DeploymentSpec,
    PreparedSpec,
    config_from_values,
    has_defaults,
    prepare_spec,
)
from PyOrchestrate.manifest.yaml_loader import ManifestError
from PyOrchestrate.web_interface.gateway_routes import (
    GatewayConfig,
    RouteSpec,
    RouteTable,
)

if TYPE_CHECKING:
    from PyOrchestrate.manifest.projection import LiveManifest

_ENGINE = "PyOrchestrate.core.workloads."


@dataclass(frozen=True)
class CommandsConfig:
    """The command interface of a manifest, on ``127.0.0.1``."""

    port: int = 5555
    allow: str = "production"
    """Preset of the commands clients may run."""


@dataclass(frozen=True)
class CompiledManifest:
    """Validated specs, in the form the Python SDK takes them."""

    config_maps: tuple[ConfigMapSpec, ...]
    deployments: tuple[DeploymentSpec, ...]
    services: tuple[ServiceSpec, ...]
    max_workers: int
    gateway: GatewayConfig | None
    commands: CommandsConfig | None = None


@dataclass(frozen=True)
class _Compiled:
    """A manifest, with its resources already prepared for the orchestrator."""

    manifest: CompiledManifest
    config_maps: Mapping[str, PreparedConfigMap]
    deployments: Mapping[str, PreparedSpec]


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


def _commands(value: object) -> CommandsConfig:
    path = "orchestrator.commands"
    entry = _fields(value, path, optional=("port", "allow"))
    port = _integer(entry.get("port", CommandsConfig.port), f"{path}.port", 1)
    if port > 65535:
        raise ManifestError(f"{path}.port: must be at most 65535")
    allow = _string(entry.get("allow", CommandsConfig.allow), f"{path}.allow")
    try:
        CommandPermissions.get_preset(allow)
    except ValueError as error:
        raise ManifestError(f"{path}.allow: {error}") from error
    return CommandsConfig(port, allow)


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
    """Check that the settings written in a Deployment are finite JSON data."""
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


def _deployment(
    name: str,
    value: object,
    agents: Mapping[str, type[AgentProtocol]],
    maps: Mapping[str, PreparedConfigMap],
    base: AgentTemplate | None,
    opaque: bool,
) -> tuple[DeploymentSpec, PreparedSpec]:
    path = f"deployments.{name}"
    entry = _fields(value, path, ("agent", "replicas"), ("config", "configRefs"))
    agent = _string(entry["agent"], f"{path}.agent")
    if agent not in agents:
        known = ", ".join(sorted(agents))
        raise ManifestError(f"{path}.agent: unknown agent {agent!r} (known: {known})")
    values = _config_values(entry.get("config", {}), f"{path}.config")
    refs = _config_refs(entry.get("configRefs", {}), f"{path}.configRefs")
    for field in refs:
        if field in values:
            raise ManifestError(f"{path}.configRefs.{field}: already set in config")
    replicas = _integer(entry["replicas"], f"{path}.replicas", 0)
    agent_class = agents[agent]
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
        template = replace(base, config=config, config_refs=refs or None)
        spec = DeploymentSpec(name, template, replicas)
        return spec, prepare_spec(spec, config_maps=maps)
    except Exception as error:
        raise ManifestError(f"{path}: {_describe(error)}") from error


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
    max_workers: int,
    running: "LiveManifest | None",
) -> None:
    """Refuse a manifest that could not start, unless it already runs like that."""
    replicas = sum(spec.replicas for spec in deployments.values())
    now: dict[str, Any] = dict(running.document) if running is not None else {}
    if not deployments and (not now or now["deployments"]):
        raise ManifestError("deployments: at least one Deployment is required")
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
        running: What the orchestrator to change is running. Its Deployments
            keep the settings made in code, and it may keep limits it already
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
        ("version", "deployments"),
        ("orchestrator", "configMaps", "services", "gateway"),
    )
    if type(root["version"]) is not int or root["version"] != 1:
        raise ManifestError("version: must be the integer 1")
    settings = _fields(
        root.get("orchestrator", {}),
        "orchestrator",
        optional=("maxWorkers", "commands"),
    )
    max_workers = _integer(
        settings.get("maxWorkers", Orchestrator.Config.max_workers),
        "orchestrator.maxWorkers",
        1,
    )
    commands = _commands(settings["commands"]) if "commands" in settings else None
    maps = _config_maps(root.get("configMaps", {}))
    prepared = {name: item for name, (_, item) in maps.items()}
    bases = running.bases if running is not None else {}
    opaque = running.opaque if running is not None else frozenset()
    compiled = {
        name: _deployment(
            name, value, agents, prepared, bases.get(name), name in opaque
        )
        for name, value in _resources(root["deployments"], "deployments").items()
    }
    deployments = {name: spec for name, (spec, _) in compiled.items()}
    _check_capacity(deployments, max_workers, running)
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
    )
    return _Compiled(
        manifest, prepared, {name: item for name, (_, item) in compiled.items()}
    )
