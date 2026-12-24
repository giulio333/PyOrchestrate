"""The answer of the ``logs`` command."""

from collections.abc import Mapping
from typing import Any

from loguru import logger

from PyOrchestrate.core.logs.collector import LogCollector
from PyOrchestrate.core.logs.line import LogLine
from PyOrchestrate.core.logs.store import LogQuery

LINES_LIMIT = 1000
"""Lines of one answer: the orchestrator serves the other commands after it."""
TEXT_LIMIT = 1_000_000
"""Characters of one answer, in messages and traces."""

_NUMBERS = {"after_seq": 0, "after_count": 0, "limit": 1}
"""The filters that are numbers, with the lowest each can be."""
_TEXTS = ("workload", "agent", "min_level", "text")


def _query(filters: Mapping[str, Any]) -> LogQuery:
    """Check the filters of a request; one that is None is left out.

    Raises:
        ValueError: Naming the filter that makes no sense.
    """
    given = {name: value for name, value in filters.items() if value is not None}
    for name, value in given.items():
        if name in _NUMBERS:
            if type(value) is not int or value < _NUMBERS[name]:
                lowest = _NUMBERS[name]
                raise ValueError(f"{name} must be an integer of at least {lowest}")
        elif name not in _TEXTS:
            raise ValueError(f"Unknown filter: {name}")
        elif not isinstance(value, str):
            raise ValueError(f"{name} must be a string")
    if (level := given.pop("min_level", None)) is not None:
        given["min_level_no"] = logger.level(level).no
    given["limit"] = min(given.get("limit", LINES_LIMIT), LINES_LIMIT)
    return LogQuery(**given)


def _told(seq: int, line: LogLine) -> dict[str, Any]:
    source = line.source
    return {
        "seq": seq,
        "t": line.t,
        "level": line.level,
        "level_no": line.level_no,
        "agent": source.agent,
        "workload": source.workload,
        "instance_id": source.instance_id,
        "generation": source.generation,
        "message": line.message,
        "trace": line.trace,
        "cut": line.cut,
        "not_received": line.not_received,
        "by_orchestrator": line.by_orchestrator,
    }


def read_logs(collector: LogCollector, filters: Mapping[str, Any]) -> dict[str, Any]:
    """Return the newest lines that the filters let through, the oldest first.

    Args:
        collector: Has the lines.
        filters: ``workload``, ``agent``, ``min_level`` and ``text`` choose the
            lines, ``limit`` how many. ``after_seq`` and ``after_count`` are the
            ``last_seq`` and the ``count`` of the answer before, to go on from it.

    Raises:
        ValueError: If a filter makes no sense.
    """
    page = collector.store.read(_query(filters))
    room = TEXT_LIMIT
    first = len(page.lines)
    for _, line in reversed(page.lines):
        room -= len(line.message) + len(line.trace or "")
        if room < 0:
            break
        first -= 1
    return {
        "lines": [_told(seq, line) for seq, line in page.lines[first:]],
        "last_seq": page.last_seq,
        "count": page.count,
        "skipped": page.skipped + first,
        "not_received": page.not_received,
        "errors": page.errors,
        "warnings": page.warnings,
        "level": collector.level,
    }
