"""Describe a running orchestrator as the manifest that would start it."""

from collections import Counter
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, fields, replace
import json
import re

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.capabilities import collect_capabilities
from PyOrchestrate.core.orchestrator.orchestrator import (
    Orchestrator,
    OrchestratorConfig,
    RunMode,
)
from PyOrchestrate.core.orchestrator.resources import Resources
from PyOrchestrate.core.permissions import CLIENTS, ClientValue, CommandPermissions
from PyOrchestrate.core.workloads.config_map import (
    ConfigMapRef,
    PreparedConfigMap,
    prepared_maps,
)
from PyOrchestrate.core.workloads.spec import (
    AgentTemplate,
    Declaration,
    render_setting,
    resolve_refs,
    with_settings,
)
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.core.workloads.state import AcceptedDeployment, AcceptedJob
from PyOrchestrate.manifest.compiler import LOG_LEVELS, CommandsConfig
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec

_LOCAL_ADDRESS = re.compile(r"tcp://127\.0\.0\.1:([1-9][0-9]{0,4})")
_PRESETS = ("production", "monitoring", "development")
_IN_DOCUMENT = {
    *("max_workers", "gateway", "allowed_commands"),
    *("enable_command_interface", "command_zmq_address", "logs_collect_level"),
}
_Document = dict[str, object]


@dataclass(frozen=True)
class CodeOnly:
    """A part of the running configuration a manifest cannot express."""

    path: tuple[str, ...]
    text: str | None = None
    """The value or the target, for a person to read; None when not shown."""


@dataclass(frozen=True)
class LiveManifest:
    """The manifest of an orchestrator, and what has to be added to it."""

    document: _Document
    agents: Mapping[str, type[AgentProtocol]]
    """Every agent class a manifest applied to it may name."""
    bases: Mapping[str, AgentTemplate]
    """The settings a Deployment keeps although the document omits them."""
    opaque: frozenset[str]
    """The Deployments whose Config takes no value from the document."""
    lost_refs: Mapping[str, frozenset[str]]
    """The Config fields whose ConfigMap no longer provides a usable value."""
    code_only: tuple[CodeOnly, ...]
    jobs: Mapping[str, AcceptedJob]
    """Every Job, those the document leaves out too."""
    config_maps: Mapping[str, PreparedConfigMap]


def commands_of(config: OrchestratorConfig) -> CommandsConfig | None:
    """Return the ``commands`` section for a Config, or None if it has no form."""
    address = _LOCAL_ADDRESS.fullmatch(config.command_zmq_address)
    if not config.enable_command_interface or address is None:
        return None
    port, allowed = int(address[1]), config.allowed_commands
    if not isinstance(allowed, Mapping):
        preset = _preset_of(allowed)
        return None if preset is None else CommandsConfig(port, preset)
    # Always with `cli`: without it a manifest would allow it less than a Config.
    named = [client for client in CLIENTS if client == "cli" or client in allowed]
    found = {client: _preset_of(allowed.get(client)) for client in named}
    presets = {client: preset for client, preset in found.items() if preset is not None}
    return CommandsConfig(port, presets) if len(presets) == len(found) else None


def _preset_of(allowed: ClientValue | None) -> str | None:
    """Return the preset that says the same as a value, None if there is none."""
    if isinstance(allowed, str):
        return allowed.lower()
    commands = CommandPermissions.ALL_COMMANDS if allowed is None else allowed
    return next(
        (name for name in _PRESETS if CommandPermissions.get_preset(name) == commands),
        None,
    )


def _name_agents(
    registered: Mapping[str, type[AgentProtocol]],
    used: Iterable[type[AgentProtocol]],
) -> dict[str, type[AgentProtocol]]:
    """Add the classes that were given in code, under names of their own."""
    agents = dict(registered)
    unnamed = [cls for cls in used if cls not in registered.values()]
    shared = Counter(cls.__name__ for cls in unnamed)
    for cls in unnamed:
        name = cls.__name__
        if shared[name] > 1 or name in agents:
            name = f"{cls.__module__}.{cls.__qualname__}"
        unique, number = name, 2
        while unique in agents:  # Classes made by the same function.
            unique, number = f"{name}#{number}", number + 1
        agents[unique] = cls
    return agents


def _written_refs(refs: Mapping[str, ConfigMapRef]) -> _Document:
    return {
        field: {
            "configMap": ref.name,
            **({"key": ref.key} if ref.key != field else {}),
        }
        for field, ref in refs.items()
    }


def _set_in_code(path: tuple[str, ...], declaration: Declaration) -> list[CodeOnly]:
    """Name what the workload at ``path`` chose and a document cannot hold."""
    found = [CodeOnly((*path, "config"))] if declaration.opaque else []
    found += [
        CodeOnly((*path, "config", field), text)
        for field, text in declaration.code_only.items()
    ]
    if declaration.base is not None and declaration.base.plugin is not None:
        found.append(CodeOnly((*path, "plugin")))
    return found


def _about(description: str | None) -> _Document:
    return {} if description is None else {"description": description}


def _deployment(
    item: AcceptedDeployment,
    agent: str,
    maps: Mapping[str, PreparedConfigMap],
) -> tuple[_Document, AgentTemplate | None, frozenset[str], list[CodeOnly]]:
    declaration, base = item.declaration, item.declaration.base
    usable = resolve_refs(item.agent_class, declaration.refs, maps)
    lost = {
        field: getattr(item.resolved, field)
        for field in declaration.refs
        if field not in usable
    }
    path = ("deployments", item.name)
    extra = _set_in_code(path, declaration)
    if lost:
        extra += [
            CodeOnly((*path, "config", field), render_setting(value))
            for field, value in lost.items()
        ]
        base = base or AgentTemplate(item.agent_class)
        base = replace(base, config=with_settings(item.agent_class, lost, base.config))
    entry = _about(item.description) | {"agent": agent, "replicas": item.replicas}
    if declaration.values:
        entry["config"] = deepcopy(dict(declaration.values))
    if usable:
        entry["configRefs"] = _written_refs(
            {field: ref for field, ref in declaration.refs.items() if field in usable}
        )
    if item.depends_on:
        entry["dependsOn"] = list(item.depends_on)
    return entry, base, frozenset(lost), extra


def _job(item: AcceptedJob, agent: str) -> _Document:
    """Describe a Job. A reference stays as written, also without its ConfigMap.

    A Deployment has replicas that go on with the last value read. The next run of a
    Job must not use an old value in silence.
    """
    declaration = item.declaration
    entry = _about(item.description) | {"agent": agent}
    if declaration.values:
        entry["config"] = deepcopy(dict(declaration.values))
    if declaration.refs:
        entry["configRefs"] = _written_refs(declaration.refs)
    entry |= {"maxAttempts": item.max_attempts, "start": item.start}
    if item.depends_on:
        entry["dependsOn"] = list(item.depends_on)
    return entry


def describe_job(live: LiveManifest, name: str) -> dict[str, object]:
    """Describe one Job, also when the document leaves it out.

    Args:
        live: The manifest of the orchestrator.
        name: The Job.

    Returns:
        The ``name``, the ``version`` an apply compares, whether it is ``managed`` by
        the manifest, the ``entry`` a document holds or would hold for it, and in
        ``code_only`` the ``path`` and the ``text`` of what the entry leaves out.

    Raises:
        KeyError: If there is no Job with this name.
    """
    job = live.jobs[name]
    agent = next(key for key, cls in live.agents.items() if cls is job.agent_class)
    return {
        "name": name,
        "version": job.version,
        "managed": job.managed,
        "entry": _job(job, agent),
        "code_only": [
            {"path": list(item.path), "text": item.text}
            for item in _set_in_code(("jobs", name), job.declaration)
        ],
    }


def can_express(
    route: RouteSpec,
    services: Mapping[str, str],
    agents: Mapping[str, type[AgentProtocol]],
) -> bool:
    """Tell whether a manifest can hold a Route.

    Args:
        route: The Route.
        services: The Deployment behind each Service a manifest can hold.
        agents: The agent class of each Deployment.
    """
    if (
        route.path is None
        or route.side_effect_capabilities
        or route.service not in services
    ):
        return False
    declared = collect_capabilities(agents[services[route.service]])
    return all(
        name in declared and not declared[name].side_effects
        for name in route.capabilities
    )


def logger_of(config: OrchestratorConfig) -> LoggerConfig | None:
    """Return the ``logger`` section for a Config, or None if it needs none or
    has no form."""
    logger = config.logger_config
    if logger == LoggerConfig() or logger.level not in LOG_LEVELS:
        return None
    return logger


def collect_level_of(config: OrchestratorConfig) -> str | None:
    """Return ``logs.collectLevel`` for a Config, or None if it needs none or
    has no form."""
    level = config.logs_collect_level
    if level == Orchestrator.Config.logs_collect_level or level not in LOG_LEVELS:
        return None
    return level


def _settings_in_code(
    config: OrchestratorConfig,
    commands: CommandsConfig | None,
    logger: LoggerConfig | None,
    collect_level: str | None,
) -> list[CodeOnly]:
    """Name the settings a manifest leaves at their defaults."""
    defaults = Orchestrator.Config(run_mode=RunMode.DAEMON)
    found = [
        CodeOnly(("orchestrator", name))
        for name in OrchestratorConfig.__annotations__
        if name not in _IN_DOCUMENT and getattr(config, name) != getattr(defaults, name)
    ]
    if commands is None and config.enable_command_interface:
        found.append(CodeOnly(("orchestrator", "commands")))
    if logger is None and config.logger_config != LoggerConfig():
        found.append(CodeOnly(("orchestrator", "logger")))
    default = Orchestrator.Config.logs_collect_level
    if collect_level is None and config.logs_collect_level != default:
        found.append(CodeOnly(("orchestrator", "logs")))
    if config.gateway is not None:
        found += [
            CodeOnly(("gateway", item.name))
            for item in fields(GatewayConfig)
            if item.name not in ("routes", "port")
            and getattr(config.gateway, item.name) != item.default
        ]
    return found


def project(
    resources: Resources,
    config: OrchestratorConfig,
    agents: Mapping[str, type[AgentProtocol]],
    commands: CommandsConfig | None,
    logger: LoggerConfig | None = None,
    collect_level: str | None = None,
) -> LiveManifest:
    """Build the manifest of the resources in force.

    Args:
        resources: The resources, however they were created.
        config: The orchestrator's Config.
        agents: The classes registered by name, such as those of ``--agents``.
        commands: The ``commands`` section the orchestrator was started with.
        logger: The ``logger`` section it was started with.
        collect_level: The ``logs.collectLevel`` it was started with.

    Returns:
        A manifest that changes nothing when it is applied, unless a Deployment
        was left behind by a ConfigMap or by a template applied without rollout. The
        Jobs that only code applied are not in it.
    """
    # Apart, so that a Job launched by code renames no class of the document.
    named = _name_agents(agents, resources.agent_classes)
    names = _name_agents(named, resources.classes_in_code)
    name_of: dict[type[AgentProtocol], str] = {}
    for name, cls in names.items():
        name_of.setdefault(cls, name)
    code_only = _settings_in_code(config, commands, logger, collect_level)
    orchestrator: _Document = {"maxWorkers": resources.max_workers}
    if commands is not None:
        allow = commands.allow
        orchestrator["commands"] = {
            "port": commands.port,
            "allow": allow if isinstance(allow, str) else dict(allow),
        }
    if logger is not None:
        section: dict[str, str] = {"level": logger.level}
        if logger.filename:
            section["filename"] = logger.filename
        orchestrator["logger"] = section
    if collect_level is not None:
        orchestrator["logs"] = {"collectLevel": collect_level}
    document: _Document = {"version": 1, "orchestrator": orchestrator}
    if resources.config_maps:
        document["configMaps"] = {
            name: json.loads(item.prepared.canonical_json)
            for name, item in resources.config_maps.items()
        }
    maps = prepared_maps(resources.config_maps)
    deployments, bases, lost_refs = {}, {}, {}
    for name, item in resources.deployments.items():
        deployments[name], base, lost_refs[name], extra = _deployment(
            item, name_of[item.agent_class], maps
        )
        if base is not None:
            bases[name] = base
        code_only += extra
    document["deployments"] = deployments
    if resources.jobs:
        document["jobs"] = {
            name: _job(job, name_of[job.agent_class])
            for name, job in resources.jobs.items()
        }
    for name, job in resources.jobs.items():
        code_only += _set_in_code(("jobs", name), job.declaration)

    classes = {name: item.agent_class for name, item in resources.deployments.items()}
    services: dict[str, str] = {}
    for name, service in resources.services.items():
        if service.workload in deployments:
            services[name] = service.workload
        else:
            code_only.append(CodeOnly(("services", name), service.workload))
    if services:
        document["services"] = {
            name: {"workload": workload} for name, workload in services.items()
        }
    routes = []
    for route in resources.routes:
        if can_express(route, services, classes):
            routes.append(
                {
                    "path": route.path,
                    "service": route.service,
                    "capabilities": list(route.capabilities),
                }
            )
        else:
            address = str(route.hostname or route.path)
            code_only.append(CodeOnly(("gateway", "routes", address), route.service))
    if routes and config.gateway is not None:
        document["gateway"] = {"port": config.gateway.port, "routes": routes}
    opaque = frozenset(
        name for name, item in resources.deployments.items() if item.declaration.opaque
    )
    jobs = {**resources.jobs, **resources.jobs_in_code}
    return LiveManifest(
        document, names, bases, opaque, lost_refs, tuple(code_only), jobs, maps
    )
