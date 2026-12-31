"""How the CLI looks: one style for every command, on a terminal and in a pipe.

The rules are those of the web console. Text has the color of the terminal, and a
color only tells a state. The colors are named, never exact: the CLI does not know the
background, and the terminal has a shade of each that can be read on it.
"""

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
import io
import sys
import textwrap
import time

from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.live import Live
from rich.measure import Measurement
from rich.table import Table
from rich.text import Text

from PyOrchestrate.utilities.names import without_controls

GOOD = "green"
BAD = "red"
WARN = "yellow"
INFO = "blue"
SOFT = "dim"
TITLE = "bold"

_WIDE = 1_000_000_000
"""Columns of a pipe: no line is wrapped, and nothing is cut."""

_BAR = 10
_SHORTEST = 14
"""Columns a name keeps, its sign included, when the others need room."""

_UNITS = (("d", 86_400), ("h", 3600), ("min", 60), ("s", 1))


def safe(text: object, style: str = "") -> Text:
    """Return text written by someone else, without what could act on the terminal.

    Args:
        text: What an agent or the orchestrator said. It is never read as markup.
        style: One of the styles of this module.
    """
    return Text(without_controls(str(text)), style)


def clock(t: float, now: float) -> str:
    """Return ``14:43``, or ``22 Dec 14:43`` on another day than ``now``."""
    moment, today = datetime.fromtimestamp(t), datetime.fromtimestamp(now)
    if moment.date() == today.date():
        return f"{moment:%H:%M}"
    return f"{moment.day} {moment:%b %H:%M}"


def duration(seconds: float) -> str:
    """Return ``1 min 26 s``: whole numbers, the two largest units at most."""
    rest = max(0, int(seconds))
    first = next((i for i, (_, size) in enumerate(_UNITS) if rest >= size), None)
    if first is None:
        return "0 s"
    parts = []
    for unit, size in _UNITS[first : first + 2]:
        count, rest = divmod(rest, size)
        if count:
            parts.append(f"{count} {unit}")
    return " ".join(parts)


def bar(percent: float) -> Text:
    """Return ten blocks, as many of them full as ``percent`` says."""
    full = min(_BAR, max(0, round(percent * _BAR / 100)))
    return Text.assemble("█" * full, ("░" * (_BAR - full), SOFT))


@dataclass(frozen=True)
class Marked:
    """A name after the sign of its state, for a cell of a table.

    Where there is no room it goes on under itself, broken after a hyphen if it can be.
    """

    mark: Text
    name: str

    def __rich_measure__(
        self, console: Console, options: ConsoleOptions
    ) -> Measurement:
        width = cell_len(self.name) + 2
        return Measurement(min(width, _SHORTEST), width)

    def __rich_console__(
        self, console: Console, options: ConsoleOptions
    ) -> RenderResult:
        name = without_controls(self.name)
        first, *others = textwrap.wrap(name, max(1, options.max_width - 2)) or [""]
        yield Text("\n").join(
            [Text.assemble(self.mark, " ", first), *(Text(f"  {o}") for o in others)]
        )


def table(
    header: Sequence[str],
    rows: Iterable[Sequence[str | Text | Marked]],
    *,
    wraps: Collection[str] | None = None,
) -> Table:
    """Lay rows out in columns, without borders.

    Args:
        header: The titles of the columns.
        rows: The cells. A ``str`` is text of someone else, as for :func:`safe`.
        wraps: The columns that give way on a narrow terminal, by going on to the next
            line. None is the first one, which has the names.
    """
    giving = {header[0]} if wraps is None else wraps
    grid = Table(box=None, pad_edge=False, padding=(0, 2, 0, 0), header_style=SOFT)
    for title in header:
        grid.add_column(
            title, no_wrap=title not in giving, overflow="fold", min_width=len(title)
        )
    for row in rows:
        grid.add_row(*(safe(cell) if isinstance(cell, str) else cell for cell in row))
    return grid


def plain_text(renderable: RenderableType, width: int | None = None) -> str:
    """Return what a pipe receives: no colors, no spaces at the end of a line.

    Args:
        renderable: What to write.
        width: Columns to fit in. None is as many as it takes.
    """
    console = Console(
        file=io.StringIO(),
        width=width or _WIDE,
        color_system=None,
        force_terminal=False,
        markup=False,
        highlight=False,
        emoji=False,
        legacy_windows=False,
    )
    with console.capture() as capture:
        console.print(renderable)
    # Only at the new lines: others, such as U+2028, are part of the text.
    lines = capture.get().removesuffix("\n").split("\n")
    return "\n".join(line.rstrip() for line in lines)


def columns() -> int:
    """Return how wide the output is: a table with much to say may leave some out."""
    return Console(file=sys.stdout).width if sys.stdout.isatty() else _WIDE


def show(renderable: RenderableType, *, error: bool = False) -> None:
    """Print to stdout, or to stderr: in color on a terminal, else as plain text."""
    stream = sys.stderr if error else sys.stdout
    if stream.isatty():
        console = Console(file=stream, markup=False, highlight=False, emoji=False)
        # The terminal wraps plain text by itself, so that it can be copied as it is.
        console.print(renderable, soft_wrap=isinstance(renderable, Text))
    else:
        print(plain_text(renderable), file=stream, flush=True)


def show_failure(text: str, *, reason: str | None = None, error: bool = False) -> None:
    """Print why something failed: after a red sign on a terminal, else after ``Error``.

    Args:
        text: The reason, as a person reads it.
        reason: The code of an expected error of a capability.
        error: Print to stderr.
    """
    stream = sys.stderr if error else sys.stdout
    if stream.isatty():
        code = f"{reason}: " if reason else ""
        show(safe(f"✕ {code}{text}", BAD), error=error)
    else:
        code = f" [{reason}]" if reason else ""
        show(safe(f"Error{code}: {text}"), error=error)


def show_warning(text: str) -> None:
    """Print to stderr, on one line, what is good to know before the answer.

    Args:
        text: What a person reads after ``!`` on a terminal, else after ``Warning``.
    """
    sign = "!" if sys.stderr.isatty() else "Warning:"
    show(safe(f"{sign} {' '.join(text.split())}", WARN), error=True)


def repeat(draw: Callable[[], RenderableType], interval: float) -> None:
    """Draw the same thing again and again, until Ctrl+C.

    A terminal has it redrawn in its place, and keeps what was there before. A pipe or a
    file keeps every one of them.

    Args:
        draw: Makes what to show. What it raises ends the repetition.
        interval: Seconds between two of them.
    """
    try:
        if not sys.stdout.isatty():
            while True:
                show(draw())
                time.sleep(interval)
        console = Console(markup=False, highlight=False, emoji=False)
        with Live(draw(), console=console, auto_refresh=False) as live:
            while True:
                time.sleep(interval)
                live.update(draw(), refresh=True)
    except KeyboardInterrupt:
        pass
