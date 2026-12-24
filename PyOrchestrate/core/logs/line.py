"""One line of the log of an agent, as the orchestrator keeps it."""

from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
import os
from traceback import walk_tb
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from loguru import Record

TEXT_LIMIT = 8192
"""Characters kept of a message, and of a trace."""
TRACE_STEPS = 50
"""Steps kept of each exception, the last ones."""
WARNING_NO = 30
ERROR_NO = 40


@dataclass(frozen=True, slots=True)
class LogSource:
    """The attempt of an agent that wrote a line."""

    agent: str
    """Name of the agent; ``pool/child`` for the child of a pool."""
    workload: str | None
    instance_id: str
    generation: int
    pool: str | None = None
    """For the child of a pool, the name of the outermost pool."""


@dataclass(frozen=True, slots=True)
class LogLine:
    """What an agent wrote, or what the orchestrator adds in its name."""

    source: LogSource
    t: float
    """When it was written, in seconds, on the clock of the agent."""
    level: str
    level_no: int
    message: str
    trace: str | None = None
    """Where an exception came from: see ``trace_of``."""
    cut: bool = False
    """Whether the message or the trace was longer than what is kept."""
    not_received: int = 0
    """Lines of the agent that were lost just before this one."""
    crash: bool = False
    """Whether it says why the agent failed."""
    by_orchestrator: bool = False


class Crash:
    """An exception bound to a message, for the orchestrator alone.

    Bound as it is, one that cannot be pickled would stop the sinks that pickle
    their records, such as those a user adds with ``enqueue=True``.
    """

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error

    def __reduce__(self) -> tuple[type["Crash"], tuple[()]]:
        return Crash, ()


def _encodable(text: str) -> str:
    """Replace what UTF-8 cannot encode, such as a file name that is not text."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _said_by(error: BaseException) -> str:
    try:
        message = str(error)
    except Exception:
        message = "<no message>"
    name = type(error).__name__
    return f"{name}: {message}" if message else name


def _chain(error: BaseException) -> list[BaseException]:
    """Return an exception with those that led to it, the first one first."""
    found: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and all(current is not item for item in found):
        found.append(current)
        hidden = current.__suppress_context__
        current = current.__cause__ or (None if hidden else current.__context__)
    return found[::-1]


def _steps(error: BaseException) -> Iterator[str]:
    for frame, line in deque(walk_tb(error.__traceback__), maxlen=TRACE_STEPS):
        code = frame.f_code
        yield f"{os.path.basename(code.co_filename)}:{line} in {code.co_name}"


def _blocks(error: BaseException) -> Iterator[str]:
    for item in _chain(error):
        if isinstance(item, BaseExceptionGroup):
            # Its own message only says how many there are.
            for inner in item.exceptions:
                yield from _blocks(inner)
        yield "\n".join([*_steps(item), _said_by(item)])


def trace_of(error: BaseException) -> str:
    """Tell where an exception came from, and those that caused it.

    It has the name of the files, the lines and the functions. The text of the
    code and the values of the variables are left out: they may be secrets.

    Args:
        error: The exception.

    Returns:
        One block for each exception, the first that happened first. Those inside
        a group come before the group.
    """
    return _encodable("\n\n".join(_blocks(error)))


def _error_in(record: "Record") -> BaseException | None:
    crash = record["extra"].get("crash")
    if isinstance(crash, Crash):
        return crash.error
    exception = record["exception"]
    return exception.value if exception is not None else None


def line_of(record: "Record", source: LogSource) -> LogLine:
    """Make a line out of a loguru record.

    Args:
        record: The record. A ``Crash`` bound to it as ``crash`` is told as an
            exception logged with ``logger.exception``.
        source: The attempt that wrote it.
    """
    message = _encodable(record["message"])
    error = _error_in(record)
    trace = None if error is None else trace_of(error)
    return LogLine(
        source=source,
        t=record["time"].timestamp(),
        level=record["level"].name,
        level_no=record["level"].no,
        message=message[:TEXT_LIMIT],
        # The end of a trace says what went wrong.
        trace=None if trace is None else trace[-TEXT_LIMIT:],
        cut=max(len(message), len(trace or "")) > TEXT_LIMIT,
        crash=isinstance(record["extra"].get("crash"), Crash),
    )
