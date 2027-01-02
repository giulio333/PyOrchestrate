"""What the CLI shows of each answer of the orchestrator, with the words of the web console."""

from collections.abc import Callable
from dataclasses import dataclass
import json
import time
from typing import Any

from rich.console import Group, RenderableType
from rich.padding import Padding
from rich.text import Text

from PyOrchestrate._cli_agents import class_card, class_list, first_paragraph
from PyOrchestrate._cli_screen import (
    BAD,
    GOOD,
    SOFT,
    TITLE,
    WARN,
    Marked,
    bar,
    columns,
    safe,
    table,
)
from PyOrchestrate.utilities.names import short_agent

Data = dict[str, Any]


@dataclass(frozen=True)
class State:
    """How a workload is, in one or two words.

    Attributes:
        mark: The sign before its name.
        word: ``Ready``, ``Running``, ``Failed``...
        detail: What else there is to know, such as the error. It may be empty.
        style: The color of the state.
    """

    mark: str
    word: str
    detail: str = ""
    style: str = ""

    def __str__(self) -> str:
        return f"{self.word}, {self.detail}" if self.detail else self.word


_ENDS = {
    "succeeded": State("✓", "Done"),
    "failed": State("✕", "Failed", style=BAD),
    "cancelled": State("○", "Stopped", style=SOFT),
    "unconfirmed": State("○", "Unconfirmed", style=SOFT),
}


def _plural(count: int, one: str) -> str:
    return f"{count} {one}" if count == 1 else f"{count} {one}s"


def _one_line(text: object) -> str:
    return " ".join(str(text).split())


def _waiting(workload: Data) -> State | None:
    """Tell what keeps the workload from starting, None if nothing does."""
    # An orchestrator older than the CLI does not tell what it waits for.
    names = [item["name"] for item in workload.get("waiting_for") or ()]
    if names:
        told = " and ".join(names) if len(names) < 3 else f"{len(names)} workloads"
        return State("○", f"Waiting for {told}", style=WARN)
    if workload["next_retry_delay"] is not None:
        return State("○", "Waiting for the next attempt", style=WARN)
    if workload["queued"]:
        return State("○", "Waiting for a slot", style=WARN)
    return None


def _deployment_state(workload: Data) -> State:
    desired = workload["desired_replicas"] or 0
    counts = (workload["ready"], workload["available"], workload["active"])
    moving = workload["queued"] + workload["starting"] + workload["stopping"]
    if all(count == desired for count in counts) and not moving:
        return State("●", "Ready", style=GOOD) if desired else _STOPPED
    revision = workload["template_revision"]
    if any(item["revision"] < revision for item in workload["instance_revisions"]):
        return State("◐", f"Moving to revision {revision}")
    if workload["ready"] < desired and (waiting := _waiting(workload)):
        return waiting
    if workload["stopping"]:
        return State("◐", "Stopping")
    return State("◐", "Starting")


_STOPPED = State("○", "Stopped", style=SOFT)


def workload_state(workload: Data) -> State:
    """Tell how a workload is, from its snapshot."""
    if workload["workload_type"] == "deployment":
        return _deployment_state(workload)
    if workload.get("runs_started") == 0:
        return State("○", "Never run", style=SOFT)
    if (result := workload["result"]) is not None:
        end = _ENDS[result]
        reason = workload["reason"] if result == "failed" else None
        return State(end.mark, end.word, _one_line(reason or ""), end.style)
    if waiting := _waiting(workload):
        return waiting
    if workload["stopping"]:
        return State("◐", "Stopping")
    progress = workload.get("progress")
    return State("●", "Running", "" if progress is None else f"{progress}%")


def marked(state: State, name: str) -> Text:
    """Return a name after the sign of its state."""
    return Text.assemble((state.mark, state.style), " ", safe(name))


def marked_cell(state: State, name: str) -> Marked:
    """Return the same for a table, where a long name goes on under itself."""
    return Marked(Text(state.mark, state.style), name)


def _ready(workload: Data) -> str:
    if workload["workload_type"] == "job":
        return "-"
    return f"{workload['ready']}/{workload['desired_replicas']}"


def _workloads(data: Data) -> RenderableType:
    rows = []
    for item in data["workloads"]:
        state = workload_state(item)
        rows.append(
            (
                marked_cell(state, item["name"]),
                item["workload_type"].capitalize(),
                _ready(item),
                safe(state, state.style),
            )
        )
    if not rows:
        return Text("No workloads yet")
    titles = ["WORKLOAD", "TYPE", "READY", "STATE"]
    return table(titles, rows, wraps=["WORKLOAD", "STATE"])


def fields(pairs: dict[str, object]) -> RenderableType:
    """Lay out names and values, leaving out the values that are empty."""
    rows = [(Text(name, SOFT), safe(value)) for name, value in pairs.items() if value]
    grid = table(["", ""], rows, wraps=[""])
    grid.show_header = False
    return grid


def workload_fields(workload: Data) -> RenderableType:
    """Lay out what the snapshot of a workload has, beside its state."""
    job = workload["workload_type"] == "job"
    replicas = f"{workload['ready']} ready of {workload['desired_replicas']}"
    revisions = ", ".join(
        f"{item['revision']} ({_plural(item['instances'], 'replica')})"
        for item in workload["instance_revisions"]
        if item["instances"]
    )
    waiting = [
        f"{item['name']} {item['reason']}" for item in workload.get("waiting_for") or ()
    ]
    runs = workload.get("runs_started")
    return fields(
        {
            "Description": workload.get("description"),
            "Type": workload["workload_type"].capitalize(),
            "Replicas": "" if job else replicas,
            "Revision": revisions or workload["template_revision"],
            "Starts": {"auto": "by itself", "manual": "when it is run"}.get(
                workload.get("start") or "", ""
            ),
            "Runs": "" if runs is None else str(runs),
            "Attempts": str(workload["attempts_started"]),
            "Depends on": ", ".join(workload.get("depends_on") or ()),
            "Waiting for": ", ".join(waiting),
        }
    )


def _workload(data: Data) -> RenderableType:
    state = workload_state(data)
    title = Text.assemble(marked(state, data["name"]), "  ", safe(state, state.style))
    return Group(title, Text(), workload_fields(data))


def _scaled(data: Data) -> RenderableType:
    count = _plural(data["desired_replicas"], "replica")
    return safe(f"{data['name']} scaled to {count}")


def _cancelled(data: Data) -> RenderableType:
    if data["result"] not in (None, "cancelled"):
        return safe(f"{data['name']} has already ended: {workload_state(data)}")
    done = "was" if data["result"] == "cancelled" else "is being"
    return safe(f"{data['name']} {done} cancelled")


def _run_job(data: Data) -> RenderableType:
    return safe(f"Run {data['runs_started']} of {data['name']} accepted")


_AGENT_STATES = {"running": GOOD, "failed": BAD, "quarantined": BAD}


def agent_state(agent: Data) -> Text:
    """Return the state of one agent, as the orchestrator tracks it."""
    # An orchestrator older than the CLI tells only if it is alive.
    told = agent.get("lifecycle_state") or (
        "running" if agent.get("alive") else "ended"
    )
    return Text(told.capitalize(), _AGENT_STATES.get(told, ""))


def agent_mark(agent: Data) -> Text:
    """Return the sign that goes before the name of an agent."""
    style = agent_state(agent).style
    if style == BAD:
        return Text("✕", style)
    return Text("●" if style == GOOD else "○", style)


def _ps(data: Data) -> RenderableType:
    agents = data.get("agents", [])
    head = (
        f"{data.get('running_count', 0)} of {len(agents)} agents running "
        f"({data.get('max_workers', 0)} worker slots)"
    )
    if waiting := data.get("waiting_count", 0):
        head += f", {waiting} waiting"
    if not agents:
        return Text(head, TITLE)
    rows = [
        (
            # Whole: it is what other commands take.
            Marked(agent_mark(agent), agent["agent_name"]),
            agent.get("workload") or "-",
            agent_state(agent),
        )
        for agent in agents
    ]
    return Group(
        Text(head, TITLE),
        Text(),
        table(["AGENT", "WORKLOAD", "STATE"], rows, wraps=["AGENT", "WORKLOAD"]),
    )


def settings(status: Data) -> Text:
    """Return how the orchestrator runs, on one line."""
    slots = f"{status.get('running_agents', 0)} of {status.get('max_workers', 0)}"
    # An orchestrator older than the CLI does not tell all of them.
    told = {
        "Run mode": status.get("run_mode"),
        "Commands": status.get("allowed"),
        "": f"{slots} worker slots",
        "Gateway": status.get("gateway"),
        "Address": status.get("command_zmq_address"),
    }
    parts = [f"{name} {value}".strip() for name, value in told.items() if value]
    return safe(" · ".join(parts), SOFT)


def agents_running(status: Data) -> Text:
    """Return the title of the orchestrator: ``3 agents running``."""
    return Text(f"{_plural(status.get('running_agents', 0), 'agent')} running", TITLE)


def _status(data: Data) -> RenderableType:
    if "name" in data:
        return Text.assemble(
            agent_mark(data), " ", safe(data["name"]), "  ", agent_state(data)
        )
    return Group(agents_running(data), settings(data))


def _commands(data: Data) -> RenderableType:
    available = data.get("total_available_commands", [])
    if "clients" in data:
        clients = {name: set(allowed) for name, allowed in data["clients"].items()}
        marks = {True: Text("✓"), False: Text("✕", SOFT)}
        rows = [
            [name, *(marks[name in allowed] for allowed in clients.values())]
            for name in available
        ]
        header = ["", *(name.upper() for name in clients)]
        return Group(Text("Commands allowed", TITLE), Text(), table(header, rows))
    # An orchestrator older than the CLI has one list for everybody.
    refused = set(data.get("restricted_commands", []))
    allowed = [name for name in available if name not in refused]
    head = f"{len(allowed)} of {len(available)} commands allowed"
    if not data.get("restrictions_active", False):
        allowed, refused = available, set()
        head = f"All {len(available)} commands allowed"
    lines = [Text(head, TITLE), Text()]
    lines += [safe(f"✓ {name}") for name in allowed]
    lines += [safe(f"✕ {name}", SOFT) for name in sorted(refused)]
    return Group(*lines)


def _operation(data: Data) -> RenderableType:
    """Tell the outcome of ``shutdown``, with how it was handled if it says so."""
    message = data.get("message", "Operation completed")
    details = [str(data[key]) for key in ("status", "reason") if data.get(key)]
    return safe(f"{message} ({', '.join(details)})" if details else message)


def _usage(capacity: Data) -> str:
    """Return the use of the default event store: ``<used>/<capacity> events``.

    ``EventStore.get_capacity_info`` has one entry per storage policy, so the figures
    are under ``stores.__default__`` and not at the top level.
    """
    store = capacity.get("stores", {}).get("__default__", {})
    return f"{store.get('current_size', 0)}/{store.get('capacity', 0)} events"


_LARGE, _MEDIUM = 120, 72
"""Columns below which a table leaves out what matters less."""

_SEVERITIES = {"ERROR": BAD, "CRITICAL": BAD, "WARNING": WARN}


def _history(data: Data) -> RenderableType:
    events, given = data.get("events", []), data.get("filters", {})
    capacity = data.get("capacity_info", {})
    labels = (
        ("agent", "agent"),
        ("event_name", "type"),
        ("last", "last"),
        ("after_seq", "after_seq"),
    )
    filters = [f"{label}={given[key]}" for key, label in labels if given.get(key)]
    if given.get("calls") is False:
        filters.append("no calls")
    parts: list[RenderableType] = [
        Text(_plural(data.get("count", 0), "event"), TITLE),
        safe(f"Buffer: {_usage(capacity)}", SOFT),
    ]
    if filters:
        parts.append(safe(f"Filters: {', '.join(filters)}", SOFT))
    calls = capacity.get("stores", {}).get("CAPABILITY_INVOKED", {})
    if calls.get("current_size"):
        kept = f"Calls: {calls['current_size']}/{calls.get('capacity', 0)}"
        parts.append(Text(kept, SOFT))
    width = columns()
    rows = []
    for event in events:
        moment = event.get("timestamp", "")[:19].replace("T", " ")
        severity = event.get("severity", "")
        agent = event.get("agent") or "-"
        cells: dict[str, str | Text] = {
            "SEQ": str(event.get("seq", 0)),
            "TIME": moment if width >= _MEDIUM else moment[11:],
            "CATEGORY": event.get("category", ""),
            "EVENT": event.get("event_name", ""),
            "AGENT": agent if width >= _LARGE else short_agent(agent),
            "SEVERITY": safe(severity, _SEVERITIES.get(severity, "")),
        }
        if width < _LARGE:
            del cells["CATEGORY"]
        rows.append(cells)
    if rows:
        grid = table(
            list(rows[0]), [list(row.values()) for row in rows], wraps=["AGENT"]
        )
        parts += [Text(), grid]
    return Group(*parts)


def _history_stats(data: Data) -> RenderableType:
    capacity = data.get("capacity_info", {})
    # The buffers have what is still kept, the counts all that was recorded: the two are
    # expected to differ, and each says which one it is.
    retained = capacity.get("summary", {}).get("total_events_approx", 0)
    parts: list[RenderableType] = [
        safe(f"Default buffer: {_usage(capacity)}"),
        safe(f"Retained in all buffers: {retained} events"),
    ]
    if agent := data.get("agent_filter"):
        parts.insert(0, safe(f"Agent: {agent}"))
    counts = data.get("statistics", {}).get("by_type", {})
    if not counts:
        return Group(*parts, Text(), Text("No event recorded"))
    ordered = sorted(counts.items(), key=lambda item: item[1], reverse=True)
    grid = table(["", " "], [(name, str(count)) for name, count in ordered])
    grid.show_header = False
    grid.columns[1].justify = "right"
    title = Text("Events recorded since start", TITLE)
    return Group(*parts, Text(), title, Padding(grid, (0, 0, 0, 2), expand=False))


def _replicas(services: list[Data]) -> list[RenderableType]:
    rows = [
        (
            item["name"],
            item["state"],
            "yes" if item["ready"] else "no",
            "yes" if item["busy"] else "no",
        )
        for entry in services
        for item in entry["replicas"]
    ]
    return [table(["REPLICA", "STATE", "READY", "BUSY"], rows)] if rows else []


def _expected_errors(services: list[Data]) -> list[RenderableType]:
    rows = [
        (spec["name"], error["reason"], first_paragraph(error["description"]) or "-")
        for entry in services
        for spec in entry["capabilities"]
        for error in spec.get("errors", ())
    ]
    titles = ["CAPABILITY", "EXPECTED ERROR", "MEANING"]
    return [table(titles, rows, wraps=["MEANING"])] if rows else []


def _capabilities(data: Data) -> RenderableType:
    """Lay out the Services, one row per capability.

    The answer about a single Service has no ``without_service``: its replicas are
    shown too.
    """
    rows: list[tuple[str, ...]] = []
    services = data.get("services", [])
    narrow = columns() < _MEDIUM
    for entry in services:
        ready = sum(item["ready"] for item in entry["replicas"])
        about = (
            entry["name"],
            entry["workload"],
            f"{ready}/{len(entry['replicas'])}",
        )
        rows += [
            (
                *about,
                spec["name"],
                "yes" if spec["side_effects"] else "no",
                spec["description"],
            )
            for spec in entry["capabilities"]
        ] or [(*about, "-", "-", "-")]
    titles = [
        "SERVICE",
        "WORKLOAD",
        "READY",
        "CAPABILITY",
        "SIDE EFFECTS",
        "DESCRIPTION",
    ]
    wraps = ["SERVICE", "WORKLOAD", "CAPABILITY", "DESCRIPTION"]
    if narrow:
        titles.remove("WORKLOAD")
        wraps.remove("WORKLOAD")
        rows = [(row[0], *row[2:]) for row in rows]
    parts: list[RenderableType] = [
        table(titles, rows, wraps=wraps) if rows else Text("No Services")
    ]
    if "without_service" not in data:
        parts += _replicas(services) + _expected_errors(services)
    elif data["without_service"]:
        names = ", ".join(data["without_service"])
        parts.append(safe(f"Without a Service, so they cannot be called: {names}"))
    return apart(parts)


def apart(parts: list[RenderableType]) -> RenderableType:
    """Put an empty line between one part and the next."""
    spaced = [item for part in parts for item in (Text(), part)]
    return Group(*spaced[1:])


def _reported_state(data: Data) -> RenderableType:
    """Lay out the state of the agents, one table for each workload.

    Replicas of different versions may have different fields: there is a column for each
    of them, with ``-`` where a replica does not have it.
    """

    def cell(replica: Data, name: str) -> str:
        if name not in replica["values"]:
            return "-"
        value = replica["values"][name]
        return _one_line(value if isinstance(value, str) else json.dumps(value))

    def reported(replica: Data) -> str:
        seconds = max(0, int(time.time() - replica["at"]))
        for size, unit in ((86400, "d"), (3600, "h"), (60, "m"), (1, "s")):
            if seconds >= size or size == 1:
                break
        age = f"{seconds // size}{unit} ago"
        return f"{age}, ended" if replica["ended"] else age

    workloads: dict[str, list[Data]] = {}
    for replica in data["replicas"]:
        workloads.setdefault(replica["workload"], []).append(replica)
    parts: list[RenderableType] = []
    for workload, replicas in workloads.items():
        names = dict.fromkeys(
            field["name"] for item in replicas for field in item["fields"]
        )
        rows = [
            (item["agent"], *(cell(item, name) for name in names), reported(item))
            for item in replicas
        ]
        titles = ["AGENT", *names, "REPORTED"]
        grid = table(titles, rows, wraps=["AGENT", *names])
        parts.append(Group(safe(workload, TITLE), grid))
    return apart(parts) if parts else Text("No agent has reported a state")


def _stats(data: Data) -> RenderableType:
    moment = data.get("timestamp", "")[11:19]
    head = Text.assemble(
        agents_running(data.get("orchestrator", {})), "  ", (moment, SOFT)
    )
    if waiting := data.get("orchestrator", {}).get("waiting_agents", 0):
        head.append(f"  {waiting} waiting", SOFT)

    def number(agent: Data, name: str, unit: str = "") -> str:
        value = agent.get(name)
        if isinstance(value, (int, float)):
            return f"{value:.0f}{unit}"
        return "-" if value in (None, "N/A") else str(value)

    width = columns()
    rows = []
    for agent in data.get("agents", []):
        cpu = agent.get("cpu_percent")
        used = Text("-", SOFT)
        if isinstance(cpu, (int, float)):
            used = Text(f"{cpu:.0f}%")
            if width >= _LARGE - 20:
                used = Text.assemble(bar(cpu), f"  {cpu:.0f}%")
        name = short_agent(agent.get("name", ""))
        cells: dict[str, str | Text | Marked] = {
            "AGENT": Marked(agent_mark(agent), name),
            "STATE": agent_state(agent),
            "CPU": used,
            "MEMORY": number(agent, "memory_mb", " MB"),
            "THREADS": number(agent, "threads"),
            "UPTIME": number(agent, "uptime"),
            "PID": number(agent, "pid"),
        }
        if width < _MEDIUM:
            del cells["THREADS"], cells["PID"]
        rows.append(cells)
    if not rows:
        return head
    grid = table(list(rows[0]), [list(row.values()) for row in rows])
    parts: list[RenderableType] = [head, Text(), grid]
    if any(agent.get("pid") is None for agent in data["agents"]):
        why = "Thread agents share the process of the orchestrator, and its numbers"
        parts += [Text(), Text(why, SOFT)]
    return Group(*parts)


def _result(data: Data) -> RenderableType:
    return safe(json.dumps(data.get("result"), indent=2, ensure_ascii=False))


_VIEWS: dict[str, Callable[[Data], RenderableType]] = {
    "ps": _ps,
    "status": _status,
    "commands": _commands,
    "shutdown": _operation,
    "stats": _stats,
    "history": _history,
    "history-stats": _history_stats,
    "capabilities": _capabilities,
    "reported_state": _reported_state,
    "agent_classes": class_list,
    "agent_class": class_card,
    "invoke": _result,
    "list_workloads": _workloads,
    "workload_status": _workload,
    "scale_workload": _scaled,
    "cancel_job": _cancelled,
    "run_job": _run_job,
}


def renderable(command: str, data: Data) -> RenderableType:
    """Return what to show of the answer to a command.

    Args:
        command: Its name on the wire, or ``agent_class`` for the card of one class.
        data: The ``data`` of an answer that succeeded.
    """
    view = _VIEWS.get(command)
    if view is None:
        return safe(json.dumps(data, indent=2, ensure_ascii=False))
    return view(data)
