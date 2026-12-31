"""The `logs` command: what the orchestrator collected, for the clients."""

import json
from tempfile import TemporaryDirectory
import time
from typing import Any

import pytest

from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.client import request
from PyOrchestrate.core.logs.line import LogLine, LogSource
from test.submitting import TEMPORARY, socket_address
from test.test_agent_classes_command import refusal, running, send
from test.test_agent_logs import SpeakingThread
from test.test_workload_lifecycle import wait_for

READ = LogSource("read-1", "read", "1" * 32, 1)
REPORT = LogSource("report", "report", "2" * 32, 3)


def add(
    engine: Orchestrator, message: str, source: LogSource = READ, **fields: Any
) -> None:
    """Add a line as if an agent had written it."""
    assert engine._log_collector is not None
    values = {"level": "INFO", "level_no": 20, **fields}
    engine._log_collector.put(LogLine(source, 12.5, message=message, **values))


def told(engine: Orchestrator, **filters: Any) -> list[str]:
    return [line["message"] for line in send(engine, "logs", [filters])["lines"]]


@pytest.fixture(scope="module")
def quiet():
    """An orchestrator without agents, for the requests that change nothing."""
    with running() as orchestrator:
        add(orchestrator, "Read 1")
        add(orchestrator, "late", level="WARNING", level_no=30)
        add(orchestrator, "failed", REPORT, level="ERROR", level_no=40)
        yield orchestrator


@pytest.fixture
def engine():
    with running() as orchestrator:
        yield orchestrator


def test_a_line_and_what_comes_with_it(engine):
    add(
        engine,
        "Corrupted file: 12.csv",
        REPORT,
        level="ERROR",
        level_no=40,
        trace="a.py:1 in f\nValueError",
        cut=True,
        not_received=3,
    )

    answer = send(engine, "logs")

    assert abs(answer.pop("now") - time.time()) < 5
    assert answer == {
        "lines": [
            {
                "seq": 1,
                "t": 12.5,
                "level": "ERROR",
                "level_no": 40,
                "agent": "report",
                "workload": "report",
                "instance_id": "2" * 32,
                "generation": 3,
                "message": "Corrupted file: 12.csv",
                "trace": "a.py:1 in f\nValueError",
                "cut": True,
                "not_received": 3,
                "by_orchestrator": False,
            }
        ],
        "last_seq": 1,
        "count": 1,
        "skipped": 0,
        "not_received": 3,
        "errors": 1,
        "warnings": 0,
        "level": "DEBUG",
        "instance": engine.instance_id,
    }


@pytest.mark.parametrize(
    "filters, found",
    [
        ({}, ["Read 1", "late", "failed"]),
        ({"workload": "read"}, ["Read 1", "late"]),
        ({"agent": "report"}, ["failed"]),
        ({"min_level": "WARNING"}, ["late", "failed"]),
        ({"text": "READ"}, ["Read 1"]),
        ({"after_seq": 2}, ["failed"]),
        ({"limit": 1}, ["failed"]),
        ({"limit": 5000}, ["Read 1", "late", "failed"]),
        (
            {"agent": None, "text": None, "after_seq": None},
            ["Read 1", "late", "failed"],
        ),
    ],
    ids=str,
)
def test_filters(quiet, filters, found):
    assert told(quiet, **filters) == found


def test_the_filters_can_be_json_text(quiet):
    answer = send(quiet, "logs", ['{"agent": "report"}'])

    assert [line["message"] for line in answer["lines"]] == ["failed"]


def test_a_reading_goes_on_from_the_one_before(engine):
    for number in range(3):
        add(engine, f"old {number}")
    first = send(engine, "logs")
    for number in range(2):
        add(engine, f"new {number}")

    page = {"after_seq": first["last_seq"], "after_count": first["count"]}
    second = send(engine, "logs", [page])

    assert [line["message"] for line in second["lines"]] == ["new 0", "new 1"]
    assert second["skipped"] == 0
    assert send(engine, "logs", [{"after_seq": second["last_seq"]}])["lines"] == []


def test_an_answer_has_no_more_than_a_thousand_lines():
    with running(logs_lines_per_agent=3000) as engine:
        for number in range(1500):
            add(engine, str(number))

        answer = send(engine, "logs", [{"limit": 2000}])

    assert (len(answer["lines"]), answer["lines"][0]["message"]) == (1000, "500")
    assert answer["skipped"] == 500


def test_a_long_answer_keeps_the_newest_lines(engine):
    for number in range(200):
        add(engine, f"{number:03}" + "x" * 7997, trace="y" * 2000)

    answer = send(engine, "logs")

    assert len(answer["lines"]) == 100  # 1,000,000 characters
    assert answer["lines"][-1]["message"].startswith("199")
    assert answer["skipped"] == 100


def test_the_answer_can_be_encoded(engine):
    engine.apply(JobSpec("speaking", SpeakingThread))
    wait_for(lambda: "a problem" in told(engine))
    add(engine, "è 日本 \u2028")

    answer = send(engine, "logs")

    assert json.dumps(answer, ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize(
    "args",
    [
        [{"color": "red"}],
        [{"after_seq": "1"}],
        [{"after_seq": True}],
        [{"after_count": -1}],
        [{"limit": 0}],
        [{"agent": 3}],
        [{"min_level": "LOUD"}],
        [{"min_level": 20}],
        ["not json"],
        ["[1]"],
        [3],
        [{}, {}],
    ],
    ids=str,
)
def test_a_request_that_makes_no_sense(quiet, args):
    assert refusal(lambda: send(quiet, "logs", args)).code == 400


def test_an_orchestrator_that_has_not_started_says_so():
    # Its command interface already answers.
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as folder:
        engine = Orchestrator(
            Orchestrator.Config(command_zmq_address=socket_address(folder))
        )
        try:
            error = refusal(lambda: send(engine, "logs"))
        finally:
            engine.shutdown()

    assert (error.code, str(error)) == (503, "The orchestrator has not started yet")


@pytest.mark.parametrize("preset", ["production", "read_only", "monitoring"])
def test_the_presets_that_only_look_do_not_allow_it(preset):
    with running(allowed_commands=preset) as engine:
        assert refusal(lambda: send(engine, "logs")).code == 403


def test_a_client_can_ask(quiet):
    answer = request(
        quiet.config.command_zmq_address,
        "logs",
        [{"agent": "report"}],
        sender="test",
        timeout=5,
    )

    assert answer["status"] == "success"
    assert [line["message"] for line in answer["data"]["lines"]] == ["failed"]
