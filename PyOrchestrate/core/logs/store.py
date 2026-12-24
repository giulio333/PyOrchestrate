"""The lines the orchestrator keeps, and how they are read."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from typing import Protocol

from PyOrchestrate.core.logs.line import ERROR_NO, WARNING_NO, LogLine, LogSource

ERRORS_PER_AGENT = 100
"""Errors kept of each agent apart from its other lines."""
ENDED_AGENTS = 20
"""Agents that ended whose lines are kept: so many with errors, and so many without."""


@dataclass(frozen=True)
class LogQuery:
    """Which lines to read: each filter narrows the others."""

    after_seq: int | None = None
    """``last_seq`` of the reading before."""
    after_count: int | None = None
    """``count`` of the reading before, with the same workload and agent."""
    limit: int = 1000
    workload: str | None = None
    agent: str | None = None
    min_level_no: int = 0
    text: str | None = None
    """Text of the message, in any case."""


@dataclass(frozen=True)
class LogPage:
    """The newest lines a query finds, and where to go on from."""

    lines: list[tuple[int, LogLine]]
    """Each line after its number, from the oldest."""
    last_seq: int
    """Number of the last line received, whatever the query."""
    count: int
    """Lines received so far from the chosen agents, at any level."""
    skipped: int
    """Lines of the chosen agents, at any level, that arrived after the reading
    before and are no longer kept, and those left out by the limit."""
    not_received: int
    """Lines of the chosen agents lost so far before they arrived."""
    errors: int
    """Errors received so far from the chosen agents."""
    warnings: int


class LogStore(Protocol):
    """Where the lines are kept. Both methods are called from any thread."""

    def add(self, line: LogLine) -> None: ...

    def read(self, query: LogQuery) -> LogPage: ...


@dataclass
class _Tally:
    count: int = 0
    not_received: int = 0
    errors: int = 0
    warnings: int = 0

    def add(self, line: LogLine) -> None:
        self.count += 1
        self.not_received += line.not_received
        if line.level_no >= ERROR_NO:
            self.errors += 1
        elif line.level_no >= WARNING_NO:
            self.warnings += 1


@dataclass
class _Space:
    """What is kept of one agent."""

    source: LogSource
    lines: deque[tuple[int, LogLine]]
    errors: deque[tuple[int, LogLine]] = field(
        default_factory=lambda: deque(maxlen=ERRORS_PER_AGENT)
    )
    tally: _Tally = field(default_factory=_Tally)

    def add(self, seq: int, line: LogLine) -> None:
        self.source = line.source
        self.lines.append((seq, line))
        if line.level_no >= ERROR_NO:
            self.errors.append((seq, line))
        self.tally.add(line)

    def kept(self) -> list[tuple[int, LogLine]]:
        first = self.lines[0][0]
        return [item for item in self.errors if item[0] < first] + list(self.lines)


class MemoryLogStore(LogStore):
    """Keeps the last lines of each agent, and its last errors, in memory.

    An agent has a space of its own: one that writes a lot takes nothing from
    the others, nor from its own errors. The spaces of the agents that ended are
    dropped as others come, from the oldest. Those with errors and those without
    are counted apart: neither takes the place of the other.
    """

    def __init__(
        self, lines_per_agent: int, alive: Callable[[LogSource], bool]
    ) -> None:
        """
        Args:
            lines_per_agent: Lines kept of each agent.
            alive: Whether an agent still runs, or will run again.
        """
        self._lines_per_agent = lines_per_agent
        self._alive = alive
        self._lock = Lock()
        self._last_seq = 0
        self._spaces: dict[str, _Space] = {}
        self._workloads: dict[str | None, _Tally] = {}
        self._all = _Tally()

    def add(self, line: LogLine) -> None:
        """Keep a line, in place of the oldest of its agent if there is no room."""
        source = line.source
        with self._lock:
            space = self._spaces.get(source.agent)
            if space is None:
                space = _Space(source, deque(maxlen=self._lines_per_agent))
                self._spaces[source.agent] = space
                space.add(self._next_seq(), line)
                self._drop_ended()
            else:
                space.add(self._next_seq(), line)
            self._workloads.setdefault(source.workload, _Tally()).add(line)
            self._all.add(line)

    def _next_seq(self) -> int:
        self._last_seq += 1
        return self._last_seq

    def _drop_ended(self) -> None:
        ended = [
            space for space in self._spaces.values() if not self._alive(space.source)
        ]
        ended.sort(key=lambda space: space.lines[-1][0])
        for failed in (True, False):
            alike = [space for space in ended if bool(space.errors) is failed]
            for space in alike[:-ENDED_AGENTS]:
                self._drop(space)

    def _drop(self, space: _Space) -> None:
        del self._spaces[space.source.agent]
        workload = space.source.workload
        if all(item.source.workload != workload for item in self._spaces.values()):
            self._workloads.pop(workload, None)

    def read(self, query: LogQuery) -> LogPage:
        """Return the newest lines a query finds."""
        # Only the copy holds the lock: an agent in a thread that writes a line
        # must not wait for a search.
        with self._lock:
            last_seq = self._last_seq
            chosen = [
                space for space in self._spaces.values() if _is_chosen(space, query)
            ]
            tally = self._tally_of(query, chosen)
            count, lost = tally.count, tally.not_received
            errors, warnings = tally.errors, tally.warnings
            kept = [item for space in chosen for item in space.kept()]
        after = query.after_seq or 0
        fresh = sorted(
            (item for item in kept if item[0] > after), key=lambda item: item[0]
        )
        found = [item for item in fresh if _matches(item[1], query)]
        lines = found[-query.limit :]
        skipped = len(found) - len(lines)
        if query.after_count is not None:
            skipped += max(0, count - query.after_count - len(fresh))
        return LogPage(lines, last_seq, count, skipped, lost, errors, warnings)

    def _tally_of(self, query: LogQuery, chosen: list[_Space]) -> _Tally:
        if query.agent is not None:
            return chosen[0].tally if chosen else _Tally()
        if query.workload is not None:
            return self._workloads.get(query.workload, _Tally())
        return self._all


def _is_chosen(space: _Space, query: LogQuery) -> bool:
    return query.agent in (None, space.source.agent) and (
        query.workload in (None, space.source.workload)
    )


def _matches(line: LogLine, query: LogQuery) -> bool:
    return line.level_no >= query.min_level_no and (
        query.text is None or query.text.casefold() in line.message.casefold()
    )
