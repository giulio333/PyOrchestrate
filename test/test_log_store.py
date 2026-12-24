"""The lines agents write, as the orchestrator keeps them."""

import pickle
import re
from typing import Any

from loguru import logger
import pytest

from PyOrchestrate.core.logs.line import (
    Crash,
    LogLine,
    LogSource,
    line_of,
    trace_of,
)
from PyOrchestrate.core.logs.store import LogPage, LogQuery, MemoryLogStore

SOURCE = LogSource("a", "work", "0" * 32, 1)


class Unprintable(Exception):
    def __str__(self) -> str:
        raise RuntimeError("no words")


def caught(call) -> BaseException:
    try:
        call()
    except Exception as error:
        return error
    raise AssertionError("nothing was raised")


def crashed() -> None:
    password = "s3cret"
    settings: dict[str, str] = {}
    settings["path"] += password


def chained() -> None:
    try:
        raise KeyError("a")
    except KeyError as error:
        raise ValueError("b") from error


def endless() -> None:
    endless()


def unprintable() -> None:
    raise Unprintable


def record(message: str, level: str = "INFO", **extra: Any) -> Any:
    """The record loguru gives to a sink for a message."""
    seen: list[Any] = []
    sink = logger.add(lambda item: seen.append(item.record), level=0, format="")
    try:
        logger.bind(**extra).log(level, "{}", message)
    finally:
        logger.remove(sink)
    return seen[0]


def test_a_line_has_what_the_agent_wrote():
    before = record("ready", "WARNING")

    line = line_of(before, SOURCE)

    assert (line.source, line.message) == (SOURCE, "ready")
    assert (line.level, line.level_no) == ("WARNING", 30)
    assert line.t == before["time"].timestamp()
    assert (line.trace, line.cut, line.not_received) == (None, False, 0)


def test_a_crash_tells_where_without_values_or_code():
    trace = trace_of(caught(crashed))

    assert trace.splitlines()[-1] == "KeyError: 'path'"
    assert re.search(r"^test_log_store\.py:\d+ in crashed$", trace, re.M)
    assert "s3cret" not in trace
    assert "password" not in trace


def test_the_cause_comes_first():
    trace = trace_of(caught(chained))

    first, second = trace.split("\n\n")
    assert first.endswith("KeyError: 'a'")
    assert second.endswith("ValueError: b")


def test_a_group_tells_the_errors_inside_it():
    # As a failure in an asyncio.TaskGroup, whose own message says nothing.
    group = ExceptionGroup("unhandled errors", [caught(crashed), ValueError("b")])

    trace = trace_of(group)

    assert "KeyError: 'path'" in trace
    assert " in crashed\n" in trace
    assert "ValueError: b" in trace
    assert trace.splitlines()[-1].startswith("ExceptionGroup: unhandled errors")


def test_an_endless_recursion_keeps_the_last_steps():
    trace = trace_of(caught(endless))

    assert trace.count(" in endless") == 50
    assert trace.splitlines()[-1].startswith("RecursionError: ")


def test_a_long_trace_keeps_its_end():
    line = line_of(record("m", crash=Crash(ValueError("x" * 20_000 + "end"))), SOURCE)

    assert line.trace is not None
    assert (len(line.trace), line.trace[-3:], line.cut) == (8192, "end", True)


def test_the_exception_of_the_logger_makes_a_trace():
    seen: list[Any] = []
    sink = logger.add(lambda item: seen.append(item.record), format="{message}")
    try:
        crashed()
    except KeyError:
        logger.exception("could not start")
    finally:
        logger.remove(sink)

    line = line_of(seen[0], SOURCE)

    assert line.message == "could not start"
    assert line.trace is not None and line.trace.endswith("KeyError: 'path'")


def test_text_that_cannot_be_encoded_still_makes_a_line():
    line = line_of(record("bad \udcff name", crash=Crash(ValueError("\udcff"))), SOURCE)

    assert line.message.encode("utf-8") == b"bad ? name"
    assert line.trace is not None
    assert line.trace.encode("utf-8").endswith(b"ValueError: ?")


def test_an_exception_without_words_still_makes_a_line():
    line = line_of(record("m", crash=Crash(caught(unprintable))), SOURCE)

    assert line.trace is not None
    assert line.trace.endswith("Unprintable: <no message>")


def test_a_crash_does_not_stop_a_sink_that_pickles_its_records():
    # As those of a user who asks loguru for enqueue=True.
    crash = Crash(Unprintable(lambda: None))

    assert pickle.loads(pickle.dumps(crash)).error is None


def test_something_else_bound_as_crash_is_no_exception():
    assert line_of(record("m", crash="yes"), SOURCE).trace is None


def test_a_long_message_is_cut():
    line = line_of(record("start" + "x" * 100_000), SOURCE)

    assert (len(line.message), line.message[:5], line.cut) == (8192, "start", True)


# The memory


class Agents:
    """Writes the lines of several agents to a store."""

    def __init__(self, *live: str, lines: int = 1000) -> None:
        self.live = set(live)
        self.store = MemoryLogStore(lines, lambda source: source.agent in self.live)

    def write(
        self,
        agent: str,
        count: int = 1,
        level_no: int = 20,
        message: str | None = None,
        workload: str | None = None,
    ) -> None:
        source = LogSource(agent, workload or agent, "0" * 32, 1)
        for number in range(count):
            text = str(number) if message is None else message
            self.store.add(LogLine(source, 0.0, "LEVEL", level_no, text))

    def read(self, **query: Any) -> LogPage:
        return self.store.read(LogQuery(**query))


def messages(page: LogPage) -> list[str]:
    return [line.message for _, line in page.lines]


def test_errors_outlive_a_flood_of_the_same_agent():
    agents = Agents("a")
    agents.write("a", level_no=40, message="boom")
    agents.write("a", 5000)

    page = agents.read(agent="a", min_level_no=40)

    assert messages(page) == ["boom"]
    assert (page.errors, page.warnings) == (1, 0)


def test_only_the_last_errors_outlive_a_flood():
    agents = Agents("a", lines=10)
    agents.write("a", 300, level_no=40)
    agents.write("a", 10, message="fine")

    page = agents.read(min_level_no=40)

    assert messages(page) == [str(number) for number in range(200, 300)]
    assert page.errors == 300


def test_an_error_still_among_the_lines_is_told_once():
    agents = Agents("a")
    agents.write("a", 2)
    agents.write("a", level_no=50, message="boom")
    agents.write("a", 1)

    assert messages(agents.read()) == ["0", "1", "boom", "0"]


def test_an_agent_does_not_push_out_the_lines_of_another():
    agents = Agents("quiet", "noisy")
    agents.write("quiet", 3)
    agents.write("noisy", 5000)

    assert messages(agents.read(agent="quiet")) == ["0", "1", "2"]
    assert len(agents.read(agent="noisy").lines) == 1000


def test_the_lines_of_several_agents_are_in_the_order_they_came():
    agents = Agents("a", "b")
    for agent in "abba":
        agents.write(agent, message=agent)

    page = agents.read()

    assert messages(page) == ["a", "b", "b", "a"]
    assert [seq for seq, _ in page.lines] == [1, 2, 3, 4]


def test_a_reading_goes_on_from_the_one_before():
    agents = Agents("a")
    agents.write("a", 3, message="old")
    first = agents.read()
    agents.write("a", 2, message="new")

    page = agents.read(after_seq=first.last_seq, after_count=first.count)

    assert messages(page) == ["new", "new"]
    assert (page.last_seq, page.count, page.skipped) == (5, 5, 0)


def test_skipped_counts_what_left_the_memory_between_two_readings():
    agents = Agents("a", "b")
    agents.write("a", 10)
    first = agents.read(agent="a")
    agents.write("a", 1500)
    agents.write("b", 700)

    page = agents.read(agent="a", after_seq=first.last_seq, after_count=first.count)

    assert (len(page.lines), page.skipped) == (1000, 500)


def test_an_error_kept_apart_is_not_skipped():
    agents = Agents("a", lines=10)
    first = agents.read()
    agents.write("a", level_no=40, message="boom")
    agents.write("a", 10)

    page = agents.read(after_seq=first.last_seq, after_count=first.count)

    assert (len(page.lines), page.skipped) == (11, 0)


def test_the_newest_lines_win_over_the_limit():
    agents = Agents("a")
    agents.write("a", 10)

    page = agents.read(limit=2)

    assert (messages(page), page.skipped) == (["8", "9"], 8)


@pytest.mark.parametrize(
    "query, found",
    [
        ({"workload": "read"}, ["Read 1", "read failed"]),
        ({"agent": "read-2"}, ["read failed"]),
        ({"min_level_no": 30}, ["read failed", "late"]),
        ({"text": "READ"}, ["Read 1", "read failed"]),
        ({"workload": "read", "text": "1"}, ["Read 1"]),
        ({"agent": "nobody"}, []),
    ],
    ids=str,
)
def test_filters(query, found):
    agents = Agents("read-1", "read-2", "report")
    agents.write("read-1", message="Read 1", workload="read")
    agents.write("read-2", message="read failed", level_no=40, workload="read")
    agents.write("report", message="late", level_no=30)

    assert messages(agents.read(**query)) == found


def test_the_totals_are_of_the_chosen_agents_at_any_level():
    agents = Agents("a", "b")
    agents.write("a", 2, level_no=30)
    agents.write("a", 1, level_no=50)
    agents.write("b", 4, level_no=40)

    of_a = agents.read(workload="a", min_level_no=40, text="nothing")
    of_all = agents.read()

    assert (of_a.errors, of_a.warnings, of_a.count) == (1, 2, 3)
    assert (of_all.errors, of_all.warnings, of_all.count) == (5, 2, 7)


def test_the_total_of_the_lines_not_received_outlives_the_line_that_told_it():
    agents = Agents("a", "b", lines=10)
    source = LogSource("a", "a", "0" * 32, 1)
    agents.store.add(LogLine(source, 0.0, "INFO", 20, "late", not_received=7))
    agents.write("a", 50)
    agents.write("b", 1)

    assert agents.read(min_level_no=40).not_received == 7
    assert agents.read(agent="a", text="nothing").not_received == 7
    assert agents.read(workload="b").not_received == 0


def test_the_last_seq_moves_also_when_nothing_matches():
    agents = Agents("a")
    agents.write("a", 3)

    page = agents.read(agent="nobody")

    assert (page.lines, page.last_seq) == ([], 3)


def test_agents_that_ended_leave_from_the_oldest_of_their_kind():
    agents = Agents()
    for number in range(25):
        agents.write(f"failed-{number}", level_no=40)
        agents.write(f"done-{number}")

    kept = {line.source.agent for _, line in agents.read().lines}

    assert kept == {f"{kind}-{n}" for kind in ("failed", "done") for n in range(5, 25)}


def test_a_live_agent_is_never_dropped():
    agents = Agents(*(f"live-{number}" for number in range(40)))
    for number in range(40):
        agents.write(f"live-{number}")
    for number in range(30):
        agents.write(f"done-{number}")

    kept = {line.source.agent for _, line in agents.read().lines}

    assert {name for name in kept if name.startswith("live")} == agents.live


def test_the_totals_outlive_the_agents_dropped():
    agents = Agents()
    for number in range(30):
        agents.write(f"done-{number}", level_no=40)

    assert agents.read().errors == 30
