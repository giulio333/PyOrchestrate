"""``pyorchestrate status``: what is going on, or one workload in detail."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import json
import time
from typing import Any, TypeAlias

from rich.console import Group, RenderableType
from rich.text import Text

from PyOrchestrate._cli_screen import (
    BAD,
    GOOD,
    SOFT,
    TITLE,
    clock,
    duration,
    safe,
    table,
)
from PyOrchestrate._cli_tables import (
    agent_mark,
    agent_state,
    agents_running,
    fields,
    marked,
    settings,
    workload_fields,
    workload_state,
)

Data: TypeAlias = dict[str, Any]
Ask: TypeAlias = Callable[[str, list[Any]], Data]
"""Sends a command with its arguments and returns the whole answer."""

_TOLD = 3600
"""Seconds a failure stays in the line under the title."""
_SHOWN_ENDED = 5
"""Ended Jobs listed before the rest is only counted."""
_LATEST = 8
"""Events in the card of a workload."""
_EVENTS = 500
"""Events of each kind asked for, to tell when the Jobs ran."""
_BAR = 10


class Refused(Exception):
    """The orchestrator refused the question.

    Attributes:
        response: Its whole answer.
    """

    def __init__(self, response: Data):
        super().__init__(response.get("error"))
        self.response = response


@dataclass(frozen=True)
class Attempt:
    """The last time a workload ran, as the history tells it."""

    started: float | None
    ended: float | None = None
    outcome: str = ""
    reason: str | None = None


def attempts(events: list[Data]) -> dict[str, Attempt]:
    """Return the last attempt of each workload, by ``workload_id``.

    Args:
        events: The registrations and the ends of the agents, in any order.
    """
    found: dict[str, Attempt] = {}
    open_since: dict[str, float] = {}
    for event in sorted(events, key=lambda item: item["seq"]):
        agent, data = event["agent"], event["data"]
        if (identifier := data.get("workload_id")) is None:
            continue
        if event["event_name"] == "agent_registered":
            open_since[agent] = event["t_wall"]
            found[identifier] = Attempt(event["t_wall"])
        elif event["event_name"] == "agent_terminated":
            found[identifier] = Attempt(
                open_since.pop(agent, None),
                event["t_wall"],
                data.get("outcome", ""),
                data.get("reason"),
            )
    return found


def _answer(ask: Ask, command: str, args: list[Any] | None = None) -> Data | None:
    """Return the data of an answer, None when the command is refused or fails."""
    response = ask(command, args or [])
    return response["data"] if response.get("status") == "success" else None


def _history(ask: Ask, **filters: object) -> list[Data]:
    data = _answer(ask, "history", [json.dumps({"calls": False, **filters})])
    return data["events"] if data else []


def _failure(workloads: list[Data], ran: dict[str, Attempt], now: float) -> str | None:
    """Tell the latest failure that nothing has made up for, None without one."""
    found = []
    for item in workloads:
        last = ran.get(item["workload_id"], Attempt(None))
        if item["workload_type"] == "job":
            failed = item["result"] == "failed"
        else:
            down = item["available"] < (item["desired_replicas"] or 0)
            failed = down and last.outcome.startswith("fail")
        if failed and (last.ended is None or now - last.ended < _TOLD):
            found.append((last.ended or 0.0, item["name"]))
    if not found:
        return None
    ended, name = max(found)
    return f"{name} failed at {clock(ended, now)}" if ended else f"{name} failed"


def _headline(workloads: list[Data], ran: dict[str, Attempt], now: float) -> Text:
    """Return the one line under the title: a failure, else what is going on."""
    if not workloads:
        return Text("No workloads yet")
    if failure := _failure(workloads, ran, now):
        return safe(f"✕ {failure}", BAD)
    for item in workloads:
        state = workload_state(item)
        if item["workload_type"] == "deployment" and state.mark in "◐○":
            if state.word != "Stopped":
                word = state.word[0].lower() + state.word[1:]
                return safe(f"{item['name']} is {word}")
    return Text("All workloads are fine", GOOD)


def _detail(item: Data, last: Attempt | None, now: float) -> Text:
    """Return what there is to know of a workload beside its state."""
    if item["workload_type"] == "deployment":
        return Text(f"{item['ready']}/{item['desired_replicas']}", SOFT)
    state = workload_state(item)
    if state.word == "Running" and (progress := item.get("progress")) is not None:
        full = round(progress * _BAR / 100)
        bar, rest = "█" * full, "░" * (_BAR - full)
        return Text.assemble(bar, (rest, SOFT), (f"  {progress}%", SOFT))
    if state.detail:
        return safe(state.detail, SOFT)
    if last is None or last.started is None:
        return Text()
    if state.word == "Running":
        return Text(f"since {clock(last.started, now)}", SOFT)
    if state.word == "Done" and last.ended is not None:
        return Text(duration(last.ended - last.started), SOFT)
    return Text()


def _jobs(jobs: list[Data], ran: dict[str, Attempt]) -> tuple[list[Data], int]:
    """Return the Jobs to list, the ended ones last, and how many are left out."""

    def ended(item: Data) -> float:
        return ran.get(item["workload_id"], Attempt(None)).ended or 0.0

    going = [item for item in jobs if item["result"] is None]
    over = sorted((i for i in jobs if i["result"] is not None), key=ended, reverse=True)
    return going + over[:_SHOWN_ENDED], len(over[_SHOWN_ENDED:])


def overview(
    status: Data, workloads: list[Data] | None, events: list[Data], now: float
) -> RenderableType:
    """Lay out what is going on: the agents, what matters most, every workload.

    Args:
        status: The answer of ``status``.
        workloads: The snapshots, None when they cannot be read.
        events: The registrations and the ends of the agents. It may be empty.
        now: The time, to write the others.
    """
    title = agents_running(status)
    if workloads is None:
        why = Text("The workloads are not shown: list_workloads is not allowed", SOFT)
        return Group(title, why, Text(), settings(status))
    ran = attempts(events)
    jobs, folded = _jobs([i for i in workloads if i["workload_type"] == "job"], ran)
    sections = {
        "Deployments": [i for i in workloads if i["workload_type"] == "deployment"],
        "Jobs": jobs,
    }
    # One grid, so that the columns of the two are in line.
    rows: list[tuple[Text, Text, Text]] = []
    for name, items in sections.items():
        if not items:
            continue
        rows += [(Text(), Text(), Text()), (Text(name, TITLE), Text(), Text())]
        for item in items:
            state = workload_state(item)
            detail = _detail(item, ran.get(item["workload_id"]), now)
            word = safe(state.word, state.style)
            rows.append((marked(state, item["name"]), detail, word))
    grid = table(["", " ", "  "], rows, wraps=[" "])
    grid.show_header = False
    parts: list[RenderableType] = [title, _headline(workloads, ran, now)]
    if rows:
        parts.append(grid)
    if folded:
        parts.append(Text(f"{folded} more ended: pyorchestrate workloads", SOFT))
    return Group(*parts, Text(), settings(status))


def _told(event: Data) -> str | None:
    """Return an event in words, None for one that another event tells better."""
    data = event["data"]
    reason = data.get("reason") or data.get("error_message")
    failed = data.get("outcome", "").startswith("fail")
    words = {
        "agent_registered": None,
        "agent_started": "started",
        "agent_ready": "is ready",
        "agent_error": f"failed, {reason}" if reason else "failed",
        "agent_terminated": None if failed else "ended",
    }
    name = event["event_name"]
    return words[name] if name in words else name


def _latest(events: list[Data]) -> RenderableType:
    rows = [
        (
            Text(f"{datetime.fromtimestamp(event['t_wall']):%H:%M:%S}", SOFT),
            event["agent"],
            " ".join(words.split()),
        )
        for event in events
        if (words := _told(event)) is not None
    ]
    grid = table(["", " ", "  "], rows[-_LATEST:], wraps=["  "])
    grid.show_header = False
    return grid


def workload_card(
    workload: Data, agents: list[Data], events: list[Data], now: float
) -> RenderableType:
    """Lay out one workload: its state, its replicas and the latest events.

    Args:
        workload: Its snapshot.
        agents: Its agents, as ``ps`` tells them. It may be empty.
        events: The events of its agents. It may be empty.
        now: The time, to write the others.
    """
    state = workload_state(workload)
    title = Text.assemble(
        marked(state, workload["name"]), "  ", safe(state, state.style)
    )
    parts: list[RenderableType] = [title, Text(), workload_fields(workload)]
    if agents:
        rows = [
            (
                # Whole: it is what `status` and `invoke --replica` take.
                Text.assemble(agent_mark(agent), " ", safe(agent["agent_name"])),
                str(agent.get("revision") or "-"),
                agent_state(agent),
            )
            for agent in agents
        ]
        parts += [Text(), table(["REPLICA", "REVISION", "STATE"], rows)]
    if events:
        parts += [Text(), Text("Latest events", TITLE), _latest(events)]
    return Group(*parts)


def _agent_card(agent: Data, listed: list[Data]) -> RenderableType:
    known = next((i for i in listed if i["agent_name"] == agent["name"]), {})
    title = Text.assemble(
        agent_mark(agent), " ", safe(agent["name"]), "  ", agent_state(agent)
    )
    about = {
        "Workload": known.get("workload"),
        "Class": known.get("class_name"),
        "Revision": known.get("revision"),
    }
    return Group(title, Text(), fields(about))


def _one(ask: Ask, name: str, now: float) -> RenderableType:
    listed = (_answer(ask, "ps") or {}).get("agents", [])
    found = ask("workload_status", [name])
    if found.get("status") == "success":
        agents = [item for item in listed if item.get("workload") == name]
        names = {item["agent_name"] for item in agents}
        events = [
            event
            for event in _history(ask, last=_EVENTS)
            if event["agent"] in names or event["data"].get("workload") == name
        ]
        return workload_card(found["data"], agents, events, now)
    answer = ask("status", [name])
    if answer.get("status") == "success":
        return _agent_card(answer["data"], listed)
    if answer.get("code") == 404 and found.get("code") == 404:
        answer = {**answer, "error": f"No workload or agent is called {name!r}"}
    raise Refused(answer)


def status_view(ask: Ask, name: str | None) -> RenderableType:
    """Ask what ``status`` shows, and lay it out.

    Args:
        ask: Sends a command to the orchestrator.
        name: A workload, or else an agent. None is the whole orchestrator.

    Raises:
        Refused: If the orchestrator does not answer the main question. What is only
            missing from the rest is left out.
    """
    now = time.time()
    if name is not None:
        return _one(ask, name, now)
    status = ask("status", [])
    if status.get("status") != "success":
        raise Refused(status)
    listed = _answer(ask, "list_workloads")
    events = [
        event
        for kind in ("agent_registered", "agent_terminated")
        for event in _history(ask, event_name=kind, last=_EVENTS)
    ]
    workloads = None if listed is None else listed["workloads"]
    return overview(status["data"], workloads, events, now)
