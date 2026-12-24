"""How the lines of an agent reach the orchestrator."""

import json
import multiprocessing
from pathlib import Path
import pickle
import subprocess
import sys
import threading
import time
from typing import Any

from loguru import logger
import pytest
import zmq

from PyOrchestrate.core.logs.collector import LogAddress, LogCollector
from PyOrchestrate.core.logs.line import LogLine, LogSource
from PyOrchestrate.core.logs.outlet import logs_for
from PyOrchestrate.core.logs.store import LogQuery, MemoryLogStore

RUNNER = Path(__file__).with_name("log_channel_runner.py")
SOURCE = LogSource("a", "work", "0" * 32, 1)
METHODS = [
    pytest.param(
        method,
        marks=pytest.mark.skipif(
            method not in multiprocessing.get_all_start_methods(),
            reason="not on this system",
        ),
    )
    for method in ("spawn", "fork")
]


def run(case: str, method: str = "spawn") -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, str(RUNNER), case, method],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture
def store():
    return MemoryLogStore(1000, lambda _: True)


@pytest.fixture
def collector(store):
    collector = LogCollector(store, "DEBUG")
    yield collector
    collector.close()


def lines(store: MemoryLogStore) -> list[LogLine]:
    return [line for _, line in store.read(LogQuery()).lines]


def wait_for_lines(store: MemoryLogStore, count: int) -> list[LogLine]:
    deadline = time.monotonic() + 5
    while len(lines(store)) < count and time.monotonic() < deadline:
        time.sleep(0.01)
    return lines(store)


@pytest.mark.parametrize("method", METHODS)
def test_lines_arrive_in_order_from_the_level_asked_for(method):
    told = run("order", method)

    assert told["lines"] == [
        ["INFO", 20, "said at INFO"],
        ["WARNING", 30, "said at WARNING"],
        ["AUDIT", 35, "said at AUDIT"],  # A level only the agent knows.
        ["ERROR", 40, "said at ERROR"],
    ]
    assert told["sources"]
    assert told["warnings"] == 2


def test_an_agent_of_this_process_needs_no_channel(store, collector):
    logs = logs_for(collector, SOURCE, process=False)
    log = logs.attach(logger, "INFO")

    log.info("here")
    logger.info("of nobody")
    logs.close()
    log.info("too late")

    assert [(line.source, line.message) for line in lines(store)] == [(SOURCE, "here")]


def test_the_higher_of_the_two_levels_counts(store):
    collector = LogCollector(store, "WARNING")
    try:
        logs = logs_for(collector, SOURCE, process=False)
        log = logs.attach(logger, "DEBUG")
        for level in ("INFO", "WARNING"):
            log.log(level, level)
        logs.close()
    finally:
        collector.close()

    assert [line.message for line in lines(store)] == ["WARNING"]


@pytest.mark.parametrize("method", METHODS)
def test_killing_a_writer_does_not_stop_the_next_one(method):
    told = run("kill", method)

    assert told["heard"] == 8
    assert told["added"] == [
        ["ERROR", "Process exited unexpectedly (its last lines may be missing)"]
    ]


@pytest.mark.parametrize("method", METHODS)
def test_a_writer_starts_while_other_threads_write(method):
    assert run("starts", method)["heard"] == 20


def test_a_full_queue_does_not_hold_the_writer():
    told = run("full")

    read, unread = told["took"]
    assert unread < 3 * read
    assert told["error"]
    assert told["not_received"] > 0
    assert told["received"] + told["not_received"] == told["written"]


def test_what_is_in_the_queue_at_the_end_arrives():
    # ZeroMQ calls a message sent once the system has it, and over TCP the system
    # may drop it when the sender closes: seen on macOS.
    assert run("tail")["accounted"] == [4001] * 10


def test_a_message_without_the_code_is_ignored(store, collector):
    context = zmq.Context()
    socket = context.socket(zmq.DEALER)
    socket.connect(collector.address.endpoint)
    code = collector.address.code.encode()
    socket.send_multipart([b"0" * 32, b"[]"])
    socket.send_multipart([code, b"\xff not what is expected"])
    socket.send_multipart([code, b"[1, 2]"])
    socket.send(b"alone")
    # The collector still listens.
    logs = logs_for(collector.address, SOURCE, process=True)
    logs.attach(logger, "INFO").info("here")
    logs.close()
    context.destroy(linger=1000)

    wait_for_lines(store, 1)
    time.sleep(0.2)
    assert [line.message for line in lines(store)] == ["here"]


def test_the_address_travels_but_does_not_show_its_code(collector):
    assert pickle.loads(pickle.dumps(collector.address)) == collector.address
    assert collector.address.code not in repr(collector.address)
    assert collector.address.endpoint.startswith("tcp://127.0.0.1:")


def test_an_attempt_that_never_wrote_and_failed_is_an_error(store, collector):
    collector.ended(SOURCE, "ValueError: no")

    (line,) = wait_for_lines(store, 1)
    assert (line.source, line.level, line.level_no) == (SOURCE, "ERROR", 40)
    assert (line.message, line.by_orchestrator) == ("ValueError: no", True)


def test_a_writer_that_vanished_without_failing_leaves_a_warning(store, collector):
    logs = logs_for(collector, SOURCE, process=False)
    logs.attach(logger, "INFO").info("here")
    collector.ended(SOURCE, None)

    try:
        line = wait_for_lines(store, 2)[-1]
    finally:
        logs.close()
    assert (line.level, line.message) == ("WARNING", "The last lines may be missing")


def test_an_attempt_that_said_it_finished_gets_no_other_line(store, collector):
    logs = logs_for(collector.address, SOURCE, process=True)
    logs.attach(logger, "INFO").info("here")
    logs.close()
    collector.ended(SOURCE, None)
    time.sleep(1.3)

    assert [line.message for line in lines(store)] == ["here"]


def test_the_lines_lost_at_the_end_are_told(store, collector):
    collector.finish(SOURCE, lost=7)

    (line,) = wait_for_lines(store, 1)
    assert (line.level, line.message) == ("WARNING", "The last lines were not received")
    assert (line.not_received, line.by_orchestrator) == (7, True)


def test_nothing_happens_after_close(store):
    collector = LogCollector(store, "DEBUG")
    late = logs_for(collector, SOURCE, process=False)
    log = late.attach(logger, "INFO")
    before = threading.active_count()

    collector.close()
    collector.close()
    log.info("too late")
    collector.ended(SOURCE, "too late")
    late.close()

    assert lines(store) == []
    assert threading.active_count() == before - 1


def test_an_agent_that_cannot_connect_keeps_its_logger():
    address = LogAddress("tcp://not an address", "0", 10)
    logs = logs_for(address, SOURCE, process=True)

    assert logs.attach(logger, "INFO") is logger
    logs.close()


def test_closing_without_a_collector_takes_one_second_at_most(store):
    collector = LogCollector(store, "DEBUG")
    logs = logs_for(collector.address, SOURCE, process=True)
    log = logs.attach(logger, "INFO")
    collector.close()
    for _ in range(3000):
        log.error("x")
    started = time.monotonic()
    logs.close()

    assert time.monotonic() - started < 1.5
