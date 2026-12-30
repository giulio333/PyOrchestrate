"""Print what ``pyorchestrate agents`` shows of the agent classes in use."""

from collections import Counter
from collections.abc import Sequence
from typing import Any

from rich.console import RenderableType
from rich.text import Text

from PyOrchestrate._cli_screen import TITLE, safe, table

_LEVELS = ("mistake", "warning", "tip")


def _columns(rows: Sequence[Sequence[str]], indent: str = "") -> list[str]:
    """Align every column but the last, which may be of any length."""
    widths = [max(map(len, column)) for column in zip(*rows)][:-1]
    return [
        indent
        + "  ".join(
            [*(cell.ljust(width) for cell, width in zip(row, widths)), row[-1]]
        ).rstrip()
        for row in rows
    ]


def _place(item: dict[str, Any] | None) -> str:
    if not item or not item.get("file"):
        return ""
    line = item.get("line")
    return f"{item['file']}:{line}" if line else item["file"]


def _count(entry: dict[str, Any]) -> str:
    if entry.get("error"):
        return "cannot be described"
    counts = Counter(check["level"] for check in entry["checks"])
    return (
        ", ".join(
            f"{counts[level]} {level}{'s' if counts[level] > 1 else ''}"
            for level in _LEVELS
            if counts[level]
        )
        or "nothing found"
    )


def _workloads(entry: dict[str, Any]) -> list[str]:
    # A Job has no rollout: it was edited while a run goes on with this class.
    older = {"job": "current run", "deployment": "older revision"}
    return [
        item["name"] if item["current"] else f"{item['name']} ({older[item['type']]})"
        for item in entry["workloads"]
    ]


def _worst(entry: dict[str, Any]) -> int:
    levels = {check["level"] for check in entry.get("checks", ())}
    if entry.get("error") or "mistake" in levels:
        return 0
    return 1 if "warning" in levels else 2


def class_list(data: dict[str, Any]) -> RenderableType:
    """Lay out the classes in use, one per line, the worst first.

    Args:
        data: The answer of ``agent_classes``.
    """
    classes = data.get("classes", [])
    if not classes:
        return Text("No agent class in use")
    names = Counter(entry["name"] for entry in classes)
    rows = [
        (
            entry["name"] if names[entry["name"]] == 1 else entry["id"],
            entry.get("template", ""),
            entry.get("runs_in", ""),
            ", ".join(_workloads(entry)),
            _count(entry),
        )
        for entry in sorted(classes, key=lambda item: (_worst(item), item["name"]))
    ]
    titles = ["CLASS", "TEMPLATE", "RUNS IN", "WORKLOADS", "CHECKS"]
    return table(titles, rows, wraps=["CLASS", "WORKLOADS"])


def first_paragraph(doc: str | None) -> str:
    """Return the first paragraph of a docstring on one line."""
    return " ".join((doc or "").partition("\n\n")[0].split())


def told_error(error: dict[str, Any]) -> str:
    """Return an expected error on one line: ``reason: what it means``."""
    meaning = first_paragraph(error["description"])
    return f"{error['reason']}: {meaning}" if meaning else error["reason"]


def _checks(entry: dict[str, Any]) -> list[str]:
    if not entry["checks"]:
        return ["  Nothing found in how the template is used."]
    lines = []
    for check in entry["checks"]:
        lines.append(
            f"  {check['level']:<8} {check['title']}  {_place(check)}".rstrip()
        )
        lines.append(f"  {'':<8} {check['text']}")
    return lines


def _life_cycle(entry: dict[str, Any]) -> list[str]:
    rows = []
    for step in entry["life_cycle"]:
        method = step["method"]
        if step["status"] == "template":
            where, text = "from the template", step["summary"]
        else:
            where = _place(method)
            text = first_paragraph(method and method["doc"]) or "No docstring."
            if step["name"] == "on_stop" and entry["runs_in"] == "process":
                # It runs elsewhere than the rest of the agent.
                text = f"{text} {step['summary']}"
        if step["status"] == "forbidden":
            where, text = "not to be overridden", f"{_place(method)}  {text}"
        rows.append((f"{step['name']}()", where, text))
    return _columns(rows, "  ")


def _call(method: dict[str, Any]) -> str:
    returns = f" -> {method['returns']}" if method["returns"] else ""
    return f"{method['name']}{method['signature'] or ''}{returns}"


def _capabilities(entry: dict[str, Any]) -> list[str]:
    lines = []
    for item in entry["capabilities"]:
        effects = "  has side effects" if item["side_effects"] else ""
        lines.append(f"  {_call(item['method'])}  {_place(item['method'])}{effects}")
        lines.append(f"    {item['description']}")
        # An orchestrator older than this CLI does not tell them.
        lines += [f"    raises {told_error(error)}" for error in item.get("errors", ())]
    return lines


def _methods(entry: dict[str, Any]) -> list[str]:
    lines = []
    for method in entry["methods"]:
        lines.append(f"  {_call(method)}  {_place(method)}")
        if text := first_paragraph(method["doc"]):
            lines.append(f"    {text}")
    return lines


def _settings(entry: dict[str, Any]) -> list[str]:
    rows = [("NAME", "TYPE", "DEFAULT", "FROM")]
    for item in entry["settings"]:
        default = "set in code" if item["set_in_code"] else item["default"]
        rows.append(
            (item["name"], item["type"] or "-", default or "-", item["declared_by"])
        )
    return _columns(rows, "  ")


def _typed(items: list[dict[str, Any]]) -> list[str]:
    rows = [(item["name"], item["type"] or "-") for item in items]
    return _columns(rows, "  ") if rows else []


def class_card(data: dict[str, Any]) -> RenderableType:
    """Lay out all that is told of one class.

    Args:
        data: The answer of ``agent_classes`` for one class.
    """
    (entry,) = data["classes"]
    if entry.get("error"):
        told = f"{entry['id']}\nCannot be described: {entry['error']}"
        return Text.assemble((entry["name"], TITLE), "\n", safe(told))
    lines = [
        f"{entry['template']} agent, in a {entry['runs_in']}",
        "  ".join(filter(None, (entry["id"], _place(entry)))),
    ]
    if entry["doc"]:
        lines += ["", entry["doc"]]
    sections = {
        "Checks": _checks(entry),
        "Used by": [f"  {name}" for name in _workloads(entry)],
        "Methods PyOrchestrate calls": _life_cycle(entry),
        "Capabilities": _capabilities(entry),
        "Methods": _methods(entry),
        "Settings": _settings(entry),
        "Attributes": _typed(entry["attributes"]),
        "Plugins": _typed(entry["plugins"]),
    }
    card = Text.assemble((entry["name"], TITLE), "\n", safe("\n".join(lines)))
    for title, body in sections.items():
        if body:
            card.append(f"\n\n{title}\n", TITLE).append_text(safe("\n".join(body)))
    return card
