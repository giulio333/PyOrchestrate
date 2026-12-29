"""The names a command can take, from the orchestrator that is running."""

from collections.abc import Iterable
from dataclasses import dataclass
import difflib
from typing import Any

from PyOrchestrate._cli_address import answers
from PyOrchestrate._cli_status import Ask, Data
from PyOrchestrate.client import OrchestratorUnavailable, request

_SHOWN = 12
"""Names in a hint: more of them would hide the error."""


@dataclass(frozen=True)
class Names:
    """The names of one kind.

    Attributes:
        kind: What they are, as in ``Deployments``.
        known: What to show for each of them: the name, and maybe something else.
    """

    kind: str
    known: dict[str, str]


def nearest(name: str, names: Iterable[str]) -> str | None:
    """Return the name that was probably meant, None if none is like it."""
    found = difflib.get_close_matches(name, list(names), n=1)
    return found[0] if found else None


def quick_ask(url: str, wait: float = 0.5) -> Ask:
    """Return a way to ask that gives up soon, for what is only a help.

    What it returns raises :class:`~PyOrchestrate.client.OrchestratorUnavailable`.

    Args:
        url: The address of the orchestrator.
        wait: Seconds to wait for each answer.
    """

    def ask(command: str, args: list[Any]) -> Data:
        if not answers(url, 0.1):
            raise OrchestratorUnavailable("No orchestrator", url, timed_out=True)
        return request(url, command, args, sender="cli", timeout=wait)

    return ask


def _listed(ask: Ask, command: str, key: str) -> list[Data]:
    response = ask(command, [])
    if response.get("status") != "success":
        return []
    return response["data"].get(key, [])


def names_for(command: str, ask: Ask, *typed: str) -> Names | None:
    """Return the names a command takes, None if it takes none or nobody tells.

    Args:
        command: As it is typed, such as ``scale``.
        ask: Sends a command to the orchestrator.
        typed: For ``invoke``, the Service and the capability already typed. What
            comes after them is a capability of the Service, then one of its replicas.
    """
    try:
        return _names_for(command, ask, typed)
    except (OrchestratorUnavailable, RuntimeError):
        return None


def _named(kind: str, items: list[Data]) -> Names:
    return Names(kind, {item["name"]: item["name"] for item in items})


def _to_call(services: list[Data], typed: tuple[str, ...]) -> Names:
    """Return what comes next in ``invoke``, after the names already typed."""
    service, capability = (*typed, None, None)[:2]
    entry = next((item for item in services if item["name"] == service), None)
    if entry is None:
        return _named("Services", services)
    if all(item["name"] != capability for item in entry["capabilities"]):
        return _named("Capabilities", entry["capabilities"])
    return _named("Replicas", entry["replicas"])


def _names_for(command: str, ask: Ask, typed: tuple[str, ...]) -> Names | None:
    if command in {"invoke", "capabilities"}:
        return _to_call(_listed(ask, "capabilities", "services"), typed)
    if command == "agents":
        return _named("Classes", _listed(ask, "agent_classes", "classes"))
    if command not in {
        *("scale", "cancel", "run-job", "status", "workload-status", "logs"),
        "reported-state",
    }:
        return None
    workloads = _listed(ask, "list_workloads", "workloads")
    if command == "scale":
        return Names(
            "Deployments",
            {
                item["name"]: f"{item['name']} ({item['desired_replicas']})"
                for item in workloads
                if item["workload_type"] == "deployment"
            },
        )
    if command in {"cancel", "run-job"}:
        jobs = [item for item in workloads if item["workload_type"] == "job"]
        if command == "cancel":
            jobs = [item for item in jobs if item["result"] is None]
        return _named("Jobs", jobs)
    return _named("Workloads", workloads)


def hint(names: Names | None, typed: str | None = None) -> str | None:
    """Return the line that helps to go on, None if there is nothing to say.

    Args:
        names: The names that would have worked.
        typed: The one that did not. None if it is missing.
    """
    # A name that is there is not what was wrong.
    if names is None or not names.known or typed in names.known:
        return None
    if typed is not None and (meant := nearest(typed, names.known)):
        return f"Did you mean {meant}?"
    shown = list(names.known.values())[:_SHOWN]
    more = len(names.known) - len(shown)
    return f"{names.kind}: {', '.join(shown)}{f' and {more} more' if more else ''}"
