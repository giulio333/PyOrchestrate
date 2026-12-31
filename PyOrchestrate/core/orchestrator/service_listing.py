"""Tell which capabilities can be called, and through which Service."""

from typing import TYPE_CHECKING, Any

from PyOrchestrate.core.capabilities.declaration import collect_capabilities

if TYPE_CHECKING:
    from PyOrchestrate.core.orchestrator.capability_broker import Replica
    from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator


def _capabilities(
    replicas: "list[Replica]", current: type | None
) -> list[dict[str, Any]]:
    """Return what a call can use now, or could with a replica.

    The replicas may run an older class than the workload has: what they accept
    counts, and the class only when none is ready.
    """
    found: dict[str, Any] = {}
    ready = [item.entry.capabilities for item in replicas if item.ready]
    if not ready and current is not None:
        ready = [collect_capabilities(current)]
    for declared in ready:
        for name, spec in declared.items():
            found.setdefault(name, spec)
    return [spec.to_dict() for spec in found.values()]


def list_services(
    orchestrator: "Orchestrator", name: str | None = None
) -> dict[str, Any]:
    """Tell the Services, their replicas and what can be called.

    Args:
        orchestrator: A running orchestrator.
        name: The only Service to tell of, or None for all.

    Returns:
        ``services``, each with its ``name``, ``workload``, the ``description`` of that
        workload or None, ``replicas`` and ``capabilities``. Without a name also
        ``without_service``: the workloads whose capabilities nobody can call, as no
        Service leads to them.

    Raises:
        KeyError: If no Service has this name.
    """
    broker = orchestrator.capability_broker
    services = broker.services()
    current = {
        item.workload: item.agent_class
        for item in orchestrator._controller.classes_in_use
        if item.current
    }
    about = {item.name: item.description for item in orchestrator.workloads()}
    chosen = sorted(services) if name is None else [services[name].name]
    told = []
    for service in chosen:
        workload = services[service].workload
        replicas = broker.replicas(workload)
        told.append(
            {
                "name": service,
                "workload": workload,
                "description": about.get(workload),
                "replicas": [
                    {
                        "name": item.entry.name,
                        "state": item.entry.state.value,
                        "ready": item.ready,
                        "busy": item.busy,
                    }
                    for item in replicas
                ],
                "capabilities": _capabilities(replicas, current.get(workload)),
            }
        )
    if name is not None:
        return {"services": told}
    reached = {spec.workload for spec in services.values()}
    alone = [
        workload
        for workload, agent_class in sorted(current.items())
        if workload not in reached and collect_capabilities(agent_class)
    ]
    return {"services": told, "without_service": alone}
