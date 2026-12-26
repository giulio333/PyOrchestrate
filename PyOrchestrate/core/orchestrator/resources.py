"""The resources an orchestrator was asked to run, read at one moment."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.workloads.config_map import AcceptedConfigMap
from PyOrchestrate.core.workloads.state import AcceptedDeployment, AcceptedJob
from PyOrchestrate.web_interface.gateway_routes import RouteSpec


@dataclass(frozen=True)
class Resources:
    """What the orchestrator should be running, with configuration values.

    Two readings are equal when nothing was changed in between. The state of the
    replicas, the runs of the Jobs and the Jobs that only code applied do not count.
    """

    generation: int
    """Grows whenever one of the resources below changes."""
    max_workers: int
    config_maps: Mapping[str, AcceptedConfigMap]
    deployments: Mapping[str, AcceptedDeployment]
    agent_classes: tuple[type[AgentProtocol], ...]
    """The classes of the Deployments and of the Jobs of a manifest accepted so far,
    removed ones included."""
    services: Mapping[str, ServiceSpec]
    routes: tuple[RouteSpec, ...]
    jobs: Mapping[str, AcceptedJob]
    """The Jobs a manifest manages."""
    jobs_in_code: Mapping[str, AcceptedJob] = field(compare=False)
    """The Jobs that only code applied. A program may launch any number of them."""
    classes_in_code: tuple[type[AgentProtocol], ...] = field(compare=False)
    """The other classes accepted so far, which only such Jobs have run."""
