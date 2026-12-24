"""The messages between the process of an agent and the collector.

The process sends lines and, for each attempt, that it ended. Before it closes the
connection it sends ``GOODBYE`` and waits for the same in return: a message that
ZeroMQ has sent may still be dropped by the system when the sender closes.
"""

from dataclasses import astuple
import json

from PyOrchestrate.core.logs.line import LogLine, LogSource

GOODBYE = b""


def pack_line(line: LogLine) -> bytes:
    """Encode a line. ``by_orchestrator`` is left out: an agent cannot claim it."""
    return json.dumps(
        [
            *astuple(line.source),
            line.t,
            line.level,
            line.level_no,
            line.message,
            line.trace,
            line.cut,
            line.not_received,
        ]
    ).encode()


def pack_end(source: LogSource, lost: int) -> bytes:
    """Encode the last message of an attempt.

    Args:
        source: The attempt.
        lost: Its lines that were lost after the last one sent.
    """
    return json.dumps([*astuple(source), lost]).encode()


def unpack(data: bytes) -> LogLine | tuple[LogSource, int]:
    """Decode a message: a line, or an attempt that ended and what it lost.

    Raises:
        ValueError: If it is neither.
    """
    fields = json.loads(data)
    if not isinstance(fields, list) or len(fields) not in (6, 12):
        raise ValueError("not a message of an agent")
    source = LogSource(*fields[:5])
    if len(fields) == 6:
        return source, int(fields[5])
    t, level, level_no, message, trace, cut, not_received = fields[5:]
    return LogLine(source, t, level, level_no, message, trace, cut, not_received)
