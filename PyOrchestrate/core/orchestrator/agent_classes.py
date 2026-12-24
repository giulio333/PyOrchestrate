"""Tell how the agent classes in use are made, and how they are connected."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from PyOrchestrate.core.agent.description import describe_agent_class

if TYPE_CHECKING:
    from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator


class AmbiguousClassError(ValueError):
    """Several classes in use have the name that was asked for."""


def _identifiers(classes: Iterable[type]) -> dict[type, str]:
    """Name each class after its module, numbering the ones that share a name."""
    seen: Counter[str] = Counter()
    found = {}
    for cls in classes:
        name = f"{cls.__module__}.{cls.__qualname__}"
        seen[name] += 1
        found[cls] = name if seen[name] == 1 else f"{name}#{seen[name]}"
    return found


def _described(orchestrator: "Orchestrator", cls: type) -> dict[str, Any]:
    try:
        return {**asdict(describe_agent_class(cls)), "error": None}
    except Exception as error:  # It must not hide the other classes.
        # Its text may come from the user's code, and hold a value.
        orchestrator.logger.warning(f"Cannot describe {cls.__name__}: {error!r}")
        return {
            "name": cls.__name__,
            "module": cls.__module__,
            "error": type(error).__name__,
        }


def list_agent_classes(
    orchestrator: "Orchestrator", name: str | None = None
) -> dict[str, Any]:
    """Describe the classes the workloads of an orchestrator are made of.

    Args:
        orchestrator: A running orchestrator.
        name: Only the class with this name or identifier. None for all.

    Returns:
        ``instance``; ``classes``, each with its ``id``, its ``workloads``, what
        :func:`~PyOrchestrate.core.agent.description.describe_agent_class` tells
        and ``error``, the kind of exception when it could not be described; ``services`` and
        ``routes``, which say how the workloads are reached.

    Raises:
        KeyError: If no class in use has this name.
        AmbiguousClassError: If more than one has it.
    """
    controller = orchestrator._controller
    # Read first: every class in use was accepted before.
    in_use = controller.classes_in_use
    identifiers = _identifiers(controller.accepted_classes)
    workloads: dict[type, list[dict[str, Any]]] = {}
    for item in in_use:
        workloads.setdefault(item.agent_class, []).append(
            {"name": item.workload, "type": item.kind, "current": item.current}
        )
    if name is not None:
        chosen = [cls for cls in workloads if identifiers[cls] == name] or [
            cls for cls in workloads if cls.__name__ == name
        ]
        if not chosen:
            raise KeyError(name)
        if len(chosen) > 1:
            names = ", ".join(identifiers[cls] for cls in chosen)
            raise AmbiguousClassError(f"Several classes are called {name!r}: {names}")
        workloads = {chosen[0]: workloads[chosen[0]]}
    resources = orchestrator.resources()
    return {
        "instance": orchestrator.instance_id,
        "classes": [
            {"id": identifiers[cls], "workloads": used, **_described(orchestrator, cls)}
            for cls, used in workloads.items()
        ],
        "services": [
            {"name": service.name, "workload": service.workload}
            for service in resources.services.values()
        ],
        "routes": [
            {
                "address": route.hostname or route.path,
                "service": route.service,
                "capabilities": list(route.capabilities),
            }
            for route in resources.routes
        ],
    }
