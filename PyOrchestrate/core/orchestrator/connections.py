"""Tell how the objects of an orchestrator are connected, and who called whom."""

from collections.abc import Mapping
from dataclasses import asdict
import time
from typing import TYPE_CHECKING, Any

from PyOrchestrate.core.agent.service_calls import service_calls
from PyOrchestrate.core.capabilities.declaration import collect_capabilities
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.orchestrator.call_ledger import Caller

if TYPE_CHECKING:
    from PyOrchestrate.core.orchestrator.capability_broker import Traffic
    from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator

_Entry = dict[str, Any]


def _capabilities(classes: Mapping[str, list[type]], workload: str) -> set[str]:
    return {
        name for cls in classes.get(workload, ()) for name in collect_capabilities(cls)
    }


def _written_calls(
    used: list[type],
    services: Mapping[str, ServiceSpec],
    classes: Mapping[str, list[type]],
) -> list[_Entry]:
    """Return the calls in the code of some classes.

    A capability that the workload behind the Service does not have is not named: it
    may be a piece of text that was read wrong.
    """
    found = []
    for call in dict.fromkeys(call for cls in used for call in service_calls(cls)):
        service = services.get(call.service) if call.service is not None else None
        entry = asdict(call)
        if service is not None and call.capability not in _capabilities(
            classes, service.workload
        ):
            entry["capability"] = None
        found.append(entry)
    return found


def _told(traffic: "Traffic", workloads: set[str], routes: set[str]) -> _Entry:
    """Return the calls and the refusals of what still exists."""

    def exists(caller: Caller) -> bool:
        known = {"workload": workloads, "route": routes}
        return caller.kind == "client" or caller.name in known[caller.kind]

    return {
        "calls": [
            {
                "from": item.caller._asdict(),
                "service": item.service,
                "workload": item.workload,
                "capability": item.capability,
                **asdict(calls),
                "running": traffic.running.get(item, 0),
            }
            for item, calls in traffic.calls.items()
            if exists(item.caller) and item.workload in workloads
        ],
        "refused": [
            {"from": caller._asdict(), "service": service, **asdict(refusals)}
            for (caller, service), refusals in traffic.refusals.items()
            if exists(caller)
        ],
    }


def list_connections(orchestrator: "Orchestrator") -> dict[str, Any]:
    """Tell what an orchestrator is made of and how its parts are connected.

    No value of a ConfigMap, argument, result or ``data`` of an error is told. The
    last message of the errors of a call is, as the capability wrote it.

    Args:
        orchestrator: A running orchestrator.

    Returns:
        ``instance`` and ``now``; ``gateway`` and ``commands``, the ways in, with the
        ``clients`` seen at the second one; ``routes``, ``services``, ``config_maps``
        and ``workloads``, each of these with its classes, the current one first, and
        the calls ``written_calls`` found in their code; ``calls``, those made since
        the orchestrator started, each with its ``expected`` errors and those that
        ``failed``, or None, and ``refused``, those that reached no replica.
    """
    controller = orchestrator._controller
    traffic = orchestrator.capability_broker.traffic()
    # Read after the calls: whoever made one was there already.
    in_use = controller.classes_in_use
    config_maps = controller.used_config_maps
    resources = orchestrator.resources()
    classes: dict[str, list[type]] = {}
    for item in in_use:
        classes.setdefault(item.workload, []).append(item.agent_class)
    kinds = {item.workload: item.kind for item in in_use}
    routes = [
        {
            "address": str(route.hostname or route.path),
            "service": route.service,
            "capabilities": list(route.capabilities),
        }
        for route in resources.routes
    ]
    gateway = orchestrator.gateway_address
    interface = orchestrator.command_interface
    clients = interface.clients_seen if interface is not None else {}
    return {
        "instance": orchestrator.instance_id,
        "now": time.time(),
        "gateway": {"host": gateway[0], "port": gateway[1]} if gateway else None,
        "commands": orchestrator.config.command_zmq_address,
        "clients": [{"name": k, "last": v} for k, v in sorted(clients.items())],
        "routes": routes,
        "services": [asdict(item) for _, item in sorted(resources.services.items())],
        "config_maps": sorted(resources.config_maps),
        "workloads": [
            {
                "name": name,
                "type": kinds[name],
                "classes": [cls.__name__ for cls in used],
                "capabilities": sorted(_capabilities(classes, name)),
                "config_maps": list(config_maps.get(name, ())),
                "written_calls": _written_calls(used, resources.services, classes),
            }
            for name, used in sorted(classes.items())
        ],
        **_told(traffic, set(classes), {str(route["address"]) for route in routes}),
    }
