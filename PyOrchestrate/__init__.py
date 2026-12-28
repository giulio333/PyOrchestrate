"""PyOrchestrate: orchestrate multi-process and multi-thread Python applications.

The package exposes a single source of truth for the version number,
``PyOrchestrate.__version__``, read at runtime from the metadata of the
installed distribution. The value therefore lives only in ``pyproject.toml``:
the CLI and the web interface import it from here instead of repeating it.
"""

from importlib.metadata import PackageNotFoundError, version as _version

try:
    __version__ = _version("PyOrchestrate")
except PackageNotFoundError:  # pragma: no cover - source checkout only
    # The package is not installed. There is nothing to read the version from:
    # once installed, pyproject.toml is not shipped next to the code, and
    # parsing it here would reintroduce the second source of truth this module
    # exists to remove.
    __version__ = "0.0.0.dev0"

__all__ = ["__version__"]


# Keep initial package loading independent of the runtime and command adapters.
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyOrchestrate.core.agent.state_reports import StateField as StateField
    from PyOrchestrate.core.attempt import OutcomeKind as OutcomeKind
    from PyOrchestrate.core.capabilities.service import ServiceSpec as ServiceSpec
    from PyOrchestrate.core.workloads.config_map import (
        ConfigMapRef as ConfigMapRef,
        ConfigMapSnapshot as ConfigMapSnapshot,
        ConfigMapSpec as ConfigMapSpec,
        ConfigValue as ConfigValue,
    )
    from PyOrchestrate.core.orchestrator.orchestrator import (
        Orchestrator as Orchestrator,
        RunMode as RunMode,
    )
    from PyOrchestrate.core.orchestrator.reported_states import (
        ReportedState as ReportedState,
    )
    from PyOrchestrate.core.utilities.event import (
        OrchestratorEvent as OrchestratorEvent,
    )
    from PyOrchestrate.core.workloads.spec import (
        AgentTemplate as AgentTemplate,
        DeploymentSpec as DeploymentSpec,
        JobSpec as JobSpec,
        WorkloadSpec as WorkloadSpec,
    )
    from PyOrchestrate.core.workloads.state import (
        RevisionCount as RevisionCount,
        UnmetDependency as UnmetDependency,
        WorkloadSnapshot as WorkloadSnapshot,
    )
    from PyOrchestrate.web_interface.gateway_routes import (
        GatewayConfig as GatewayConfig,
        RouteSpec as RouteSpec,
    )


__all__ += [
    "ServiceSpec",
    "GatewayConfig",
    "RouteSpec",
    "ConfigMapRef",
    "ConfigMapSnapshot",
    "ConfigMapSpec",
    "ConfigValue",
    "Orchestrator",
    "OrchestratorEvent",
    "OutcomeKind",
    "RunMode",
    "AgentTemplate",
    "DeploymentSpec",
    "JobSpec",
    "WorkloadSpec",
    "WorkloadSnapshot",
    "RevisionCount",
    "UnmetDependency",
    "ReportedState",
    "StateField",
]


# Hidden from type checkers: they would take any name as valid.
if not TYPE_CHECKING:

    def __getattr__(name: str):
        from importlib import import_module

        if name in {"GatewayConfig", "RouteSpec"}:
            return getattr(
                import_module("PyOrchestrate.web_interface.gateway_routes"), name
            )
        if name == "ServiceSpec":
            return getattr(
                import_module("PyOrchestrate.core.capabilities.service"), name
            )
        if name in {
            "ConfigMapRef",
            "ConfigMapSnapshot",
            "ConfigMapSpec",
            "ConfigValue",
        }:
            return getattr(
                import_module("PyOrchestrate.core.workloads.config_map"), name
            )
        if name in {"Orchestrator", "RunMode"}:
            return getattr(
                import_module("PyOrchestrate.core.orchestrator.orchestrator"), name
            )
        if name in {"AgentTemplate", "DeploymentSpec", "JobSpec", "WorkloadSpec"}:
            return getattr(import_module("PyOrchestrate.core.workloads.spec"), name)
        if name in {"WorkloadSnapshot", "RevisionCount", "UnmetDependency"}:
            return getattr(import_module("PyOrchestrate.core.workloads.state"), name)
        if name == "ReportedState":
            return getattr(
                import_module("PyOrchestrate.core.orchestrator.reported_states"), name
            )
        if name == "StateField":
            return getattr(
                import_module("PyOrchestrate.core.agent.state_reports"), name
            )
        if name == "OrchestratorEvent":
            return getattr(import_module("PyOrchestrate.core.utilities.event"), name)
        if name == "OutcomeKind":
            return getattr(import_module("PyOrchestrate.core.attempt"), name)
        raise AttributeError(name)


def __dir__() -> list[str]:
    """List the public names too, that are loaded on first use."""
    return sorted(set(globals()) | set(__all__))
