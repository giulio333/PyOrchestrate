"""The messages between the process of an agent and the collector.

The process sends lines and, for each attempt, that it wrote the last. Before it
closes the connection it sends ``GOODBYE`` and waits for the same in return: a
message that ZeroMQ has sent may still be dropped by the system when the sender
closes.
"""

from dataclasses import astuple, dataclass
import json

from PyOrchestrate.core.logs.line import LogLine, LogSource

GOODBYE = b""


@dataclass(frozen=True, slots=True)
class Finished:
    """An attempt will write no more."""

    source: LogSource
    lost: int
    """Its lines that were lost after the last one sent."""


@dataclass(frozen=True, slots=True)
class Ended:
    """An attempt is over, says the orchestrator inside a pool."""

    source: LogSource
    failure: str | None
    """Why it failed, None if it did not."""


def pack(message: LogLine | Finished | Ended) -> bytes:
    """Encode a message. ``by_orchestrator`` is left out: an agent cannot claim it."""
    source = astuple(message.source)
    if isinstance(message, Finished):
        return json.dumps(["finished", source, message.lost]).encode()
    if isinstance(message, Ended):
        return json.dumps(["ended", source, message.failure]).encode()
    line = message
    text = (line.level, line.level_no, line.message, line.trace, line.cut)
    fields = (line.t, *text, line.not_received, line.crash)
    return json.dumps(["line", source, *fields]).encode()


def unpack(data: bytes) -> LogLine | Finished | Ended:
    """Decode a message.

    Raises:
        ValueError: If it is not one of the three.
        TypeError: Likewise.
    """
    kind, source, *fields = json.loads(data)
    kinds = {"line": LogLine, "finished": Finished, "ended": Ended}
    if kind not in kinds:
        raise ValueError(f"unknown message: {kind}")
    return kinds[kind](LogSource(*source), *fields)
