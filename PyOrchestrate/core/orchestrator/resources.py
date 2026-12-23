"""The resources an orchestrator was asked to run, read at one moment."""

from collections.abc import Mapping
from dataclasses import dataclass

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.workloads.config_map import AcceptedConfigMap
from PyOrchestrate.core.workloads.state import AcceptedDeployment
from PyOrchestrate.web_interface.gateway_routes import RouteSpec


@dataclass(frozen=True)
class Resources:
    """What the orchestrator should be running, with configuration values.

    Two readings are equal when nothing was changed in between; the state of the
    replicas does not count. Jobs are not included.
    """

    generation: int
    """Grows whenever one of the resources below changes."""
    max_workers: int
    config_maps: Mapping[str, AcceptedConfigMap]
    deployments: Mapping[str, AcceptedDeployment]
    agent_classes: tuple[type[AgentProtocol], ...]
    """The classes of every Deployment accepted so far, removed ones included."""
    services: Mapping[str, ServiceSpec]
    routes: tuple[RouteSpec, ...]
