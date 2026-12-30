"""``pyorchestrate logs``: what the agents write, once or as they write it."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
import json
import time
from typing import Any

from rich.text import Text

from PyOrchestrate._cli_screen import (
    BAD,
    INFO,
    SOFT,
    WARN,
    safe,
    show,
    show_failure,
    table,
)
from PyOrchestrate._cli_status import Ask, Data, Refused
from PyOrchestrate.utilities.names import short_agent

PAUSE = 0.5
"""Seconds between two readings of ``--follow``."""

_LEVEL = 8
_ERROR_NO, _WARNING_NO, _INFO_NO = 40, 30, 20


@dataclass(frozen=True)
class NewStart:
    """Another orchestrator answers at the address: its lines are numbered from one."""


@dataclass(frozen=True)
class SilentOrchestrator:
    """The orchestrator does not answer any more. It is told once, until it does."""


def _tone(level_no: int) -> str:
    if level_no >= _ERROR_NO:
        return BAD
    if level_no >= _WARNING_NO:
        return WARN
    return INFO if level_no >= _INFO_NO else SOFT


def _moment(t: float) -> str:
    moment = datetime.fromtimestamp(t)
    if moment.date() == datetime.now().date():
        return f"{moment:%H:%M:%S}"
    return f"{moment.day} {moment:%b %H:%M:%S}"


def log_line(line: Data, width: int = 0) -> Text:
    """Lay out a line of the logs: time, level, agent and message.

    The other lines of the message, and the trace, go under the first one.

    Args:
        line: As the ``logs`` command gives it.
        width: Columns for the name of the agent.
    """
    agent = short_agent(line["agent"]).ljust(width)
    level_no = line["level_no"]
    head = Text.assemble(
        (_moment(line["t"]), SOFT),
        "  ",
        (line["level"].ljust(_LEVEL), _tone(level_no)),
        "  ",
        safe(agent, SOFT),
        "  ",
    )
    margin = " " * len(head.plain)
    message, *more = safe(line["message"]).plain.rstrip("\n").split("\n")
    head.append(message, SOFT if level_no < _INFO_NO else "")
    trace = safe(line.get("trace") or "").plain.rstrip("\n")
    for text, style in (("\n".join(more), ""), (trace, SOFT)):
        if text:
            indented = "".join(f"\n{margin}{part}" for part in text.split("\n"))
            head.append(indented, style)
    if line.get("cut"):
        head.append(f"\n{margin}… (cut)", SOFT)
    return head


def pages(
    ask: Ask, filters: dict[str, Any], *, follow: bool, pause: float = PAUSE
) -> Iterator[Data | NewStart | SilentOrchestrator]:
    """Read the logs, and go on reading what comes next.

    Args:
        ask: Sends a command to the orchestrator.
        filters: Those of the ``logs`` command. ``limit`` is for the first reading only.
        follow: Whether to go on after the first reading, without an end.
        pause: Seconds between two readings.

    Yields:
        The answer to each reading, which may have no line. When following, also what
        happens to the orchestrator.

    Raises:
        Refused: If the orchestrator refuses.
        RuntimeError: If it does not answer the first time.
    """
    asked = filters
    instance = None
    silent = False
    while True:
        try:
            response = ask("logs", [asked])
        except RuntimeError:
            if instance is None:
                raise
            if not silent:
                yield SilentOrchestrator()
            silent = True
            time.sleep(pause)
            continue
        if response.get("status") != "success":
            raise Refused(response)
        silent = False
        page = response["data"]
        chosen = {name: value for name, value in filters.items() if name != "limit"}
        if instance not in (None, page["instance"]):
            # The numbers of the lines are those of another orchestrator: read them all,
            # and have it tell how many are not kept any more.
            instance = page["instance"]
            asked = {**chosen, "after_seq": 0, "after_count": 0}
            yield NewStart()
            continue
        instance = page["instance"]
        yield page
        if not follow:
            return
        asked = {
            **chosen,
            "after_seq": page["last_seq"],
            "after_count": page["count"],
        }
        time.sleep(pause)


def _whose(ask: Ask, name: str) -> dict[str, str]:
    """Return the filter for a name: that of a workload, or else of one agent.

    Raises:
        Refused: If nobody has that name, or the logs are refused.
    """
    for kind in ("workload", "agent"):
        response = ask("logs", [{kind: name, "limit": 1}])
        if response.get("status") != "success":
            raise Refused(response)
        if response["data"]["count"]:
            return {kind: name}
    # Nobody with this name has written yet. It may still be there.
    if ask("workload_status", [name]).get("code") != 404:
        return {"workload": name}
    if ask("status", [name]).get("code") != 404:
        return {"agent": name}
    told = f"No workload or agent is called {name!r}"
    raise Refused({"status": "error", "code": 404, "error": told})


class _Printer:
    """Prints the pages: the lines on stdout, all the rest on stderr."""

    def __init__(self, as_json: bool) -> None:
        self._as_json = as_json
        self._width = 0
        self._lost = 0
        self._first = True

    def page(self, page: Data) -> None:
        first, self._first = self._first, False
        lost = page["not_received"] - self._lost
        self._lost = page["not_received"]
        # Those that the limit leaves out of the first reading were not asked for.
        if page["skipped"] and not first:
            self._note(f"{page['skipped']} lines skipped: too many to print")
        if lost > 0:
            self._note(f"{lost} lines lost before they reached the orchestrator")
        lines = page["lines"]
        if first and not lines:
            self._note("No lines to show")
        if self._as_json:
            for line in lines:
                print(json.dumps(line, ensure_ascii=False), flush=True)
            return
        names = [len(short_agent(line["agent"])) for line in lines]
        self._width = max([self._width, *names])
        if lines:
            # In one go: a terminal draws them faster.
            show(Text("\n").join(log_line(line, self._width) for line in lines))

    def event(self, event: NewStart | SilentOrchestrator) -> None:
        if isinstance(event, NewStart):
            self._lost = 0
            self._note("The orchestrator was started again")
        else:
            self._note("The orchestrator does not answer: waiting for it, Ctrl+C stops")

    def _note(self, text: str) -> None:
        show(safe(text, SOFT), error=True)


def _show_refusal() -> None:
    show_failure("This orchestrator does not allow the logs")
    rows = [
        (Text("  In orchestrator.yaml:", SOFT), "allow: development, under commands"),
        (Text("  In Python:", SOFT), 'Config(allowed_commands="development")'),
    ]
    grid = table(["", " "], rows, wraps=[" "])
    grid.show_header = False
    show(Text("What the agents write may be confidential. To allow it:"))
    show(grid)


def run_logs(
    ask: Ask,
    name: str | None,
    *,
    level: str | None,
    text: str | None,
    last: int,
    follow: bool,
    as_json: bool,
) -> None:
    """Carry out ``logs``.

    Args:
        ask: Sends a command to the orchestrator.
        name: A workload, or else an agent. None is all of them.
        level: The lowest level to show, in any case.
        text: What the messages must contain, in any case.
        last: How many lines to start from.
        follow: Whether to go on with the lines that come next.
        as_json: Print one JSON object for each line.

    Raises:
        Refused: If the orchestrator refuses. In JSON always, else only for a reason
            other than its permissions, which is told here.
        RuntimeError: If it does not answer.
    """
    printer = _Printer(as_json)
    try:
        filters: dict[str, Any] = {"limit": last}
        if level:
            filters["min_level"] = level.upper()
        if text:
            filters["text"] = text
        if name is not None:
            filters.update(_whose(ask, name))
        for item in pages(ask, filters, follow=follow):
            if isinstance(item, dict):
                printer.page(item)
            else:
                printer.event(item)
    except Refused as refused:
        if as_json or refused.response.get("code") != 403:
            raise
        _show_refusal()
    except KeyboardInterrupt:
        pass  # The way to end `--follow`.
