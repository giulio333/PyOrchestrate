"""What an agent does with a state, before the orchestrator has it."""

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
import math
import multiprocessing
import os
import pickle
from threading import Thread
import time
from typing import Annotated, ClassVar, Literal

import pytest

from PyOrchestrate.agent import BaseThreadAgent
from PyOrchestrate.core.agent import state_reports
from PyOrchestrate.core.agent.state_reports import (
    LONGEST_TEXT,
    StateField,
    StateReport,
    StateReports,
    read_state,
)
from PyOrchestrate.core.messages import AgentClosing, AgentReady, AgentStarted


@dataclass(frozen=True)
class QueueState:
    pending: Annotated[int, "Messages waiting in the queue"]
    processed: int
    phase: Literal["idle", "busy"] = "idle"


def test_fields_and_values_are_read_from_the_dataclass():
    before = time.time()
    report = read_state(QueueState(3, 10, "busy"))

    assert report.values == {"pending": 3, "processed": 10, "phase": "busy"}
    assert report.fields == (
        StateField("pending", {"type": "integer"}, "Messages waiting in the queue"),
        StateField("processed", {"type": "integer"}, None),
        StateField("phase", {"enum": ["idle", "busy"]}, None),
    )
    assert before <= report.at <= time.time()


@pytest.mark.parametrize(
    "hint, value",
    [
        (int, 1),
        (float, 1.5),
        (float, 2),
        (bool, True),
        (str, "text"),
        (Literal[1, "a", True], "a"),
        (int | None, None),
        (int | None, 4),
        (Literal["a"] | None, None),
        (Annotated[float | None, "Seconds"], None),
    ],
)
def test_every_plain_type_is_accepted(hint, value):
    @dataclass
    class State:
        value: hint  # type: ignore[valid-type]

    assert read_state(State(value)).values == {"value": value}


def test_a_state_may_inherit_and_leave_fields_out():
    @dataclass
    class Base:
        kind: ClassVar[str] = "queue"
        pending: int

    @dataclass
    class State(Base):
        phase: str
        started: list[str] = field(init=False, default_factory=list)

    assert read_state(State(1, "idle")).values == {"pending": 1, "phase": "idle"}


class Phase(StrEnum):
    BUSY = "busy"


class Level(IntEnum):
    HIGH = 3


def test_values_of_other_types_become_built_in():
    values = read_state(QueueState(Level.HIGH, 1, Phase.BUSY)).values  # type: ignore

    assert values == {"pending": 3, "processed": 1, "phase": "busy"}
    assert [type(value) for value in values.values()] == [int, int, str]


@pytest.mark.parametrize("hint", [list[int], list, dict[str, int], dict, None, bytes])
@pytest.mark.parametrize("optional", [False, True])
def test_other_types_are_refused(hint, optional):
    if optional and hint is not None:
        hint = hint | None

    @dataclass
    class State:
        value: hint  # type: ignore[valid-type]

    with pytest.raises(TypeError, match="State.value is not int, float, bool, str"):
        read_state(State(None))


def test_a_dataclass_inside_another_is_refused():
    @dataclass
    class State:
        queue: QueueState | None

    with pytest.raises(TypeError, match="State.queue is not int"):
        read_state(State(QueueState(1, 1)))


@pytest.mark.parametrize(
    "state, told",
    [
        ({"pending": 1}, "not dict"),
        (QueueState, "not QueueState"),
        (None, "not NoneType"),
    ],
)
def test_only_an_instance_of_a_dataclass_is_a_state(state, told):
    with pytest.raises(TypeError, match=f"must be an instance of a dataclass, {told}"):
        read_state(state)


@pytest.mark.parametrize(
    "state, told",
    [
        (QueueState("3", 1), "QueueState.pending: expected an integer, got str"),
        (QueueState(True, 1), "QueueState.pending: expected an integer, got bool"),
        (QueueState(1, 1, "off"), r"QueueState.phase: expected one of \['idle'"),
    ],
)
def test_a_value_of_another_type_is_refused(state, told):
    with pytest.raises(TypeError, match=told):
        read_state(state)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_a_number_that_is_not_finite_is_refused(value):
    @dataclass
    class State:
        load: float | None

    with pytest.raises(ValueError, match="State.load: .* is not a finite number"):
        read_state(State(value))


def test_an_unknown_type_is_told():
    @dataclass
    class State:
        value: "Nowhere"  # type: ignore[name-defined]  # noqa: F821

    with pytest.raises(TypeError, match="cannot resolve the types of State"):
        read_state(State(1))


def test_text_is_cut_and_can_always_be_encoded():
    @dataclass
    class State:
        text: str

    assert read_state(State("a" * LONGEST_TEXT)).values["text"] == "a" * LONGEST_TEXT
    cut = read_state(State("a" * (LONGEST_TEXT + 1))).values["text"]
    assert cut == "a" * LONGEST_TEXT + "…"
    assert read_state(State("a\udcff")).values["text"] == "a?"


def report(number: int) -> StateReport:
    return StateReport((), {"number": number}, time.time())


def numbers(sent: list[StateReport]) -> list[int]:
    return [item.values["number"] for item in sent]


def test_the_first_state_goes_at_once_and_only_the_last_of_the_others(monkeypatch):
    monkeypatch.setattr(state_reports, "INTERVAL", 0.3)
    sent: list[StateReport] = []
    reports = StateReports()
    reports.open(sent.append)

    reports.put(report(0))
    deadline = time.monotonic() + 5
    while not sent and time.monotonic() < deadline:
        time.sleep(0.005)
    assert numbers(sent) == [0]
    for number in range(1, 100):
        reports.put(report(number))
    while len(sent) < 2 and time.monotonic() < deadline:
        time.sleep(0.005)

    assert numbers(sent) == [0, 99]
    reports.close()
    assert numbers(sent) == [0, 99]


def test_closing_sends_the_last_state_without_waiting():
    sent: list[StateReport] = []
    reports = StateReports()
    reports.open(sent.append)
    for number in range(100):
        reports.put(report(number))

    began = time.monotonic()
    reports.close()

    assert time.monotonic() - began < state_reports.INTERVAL
    assert numbers(sent)[-1] == 99
    assert len(sent) <= 2
    reports.put(report(100))
    reports.close()
    assert numbers(sent)[-1] == 99


def test_several_threads_can_report():
    sent: list[StateReport] = []
    reports = StateReports()
    reports.open(sent.append)

    def flood():
        for number in range(2000):
            reports.put(report(number))

    threads = [Thread(target=flood) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    reports.close()

    assert numbers(sent)[-1] == 1999
    assert len(sent) < 20


def test_nothing_happens_before_it_is_open():
    reports = StateReports()
    reports.put(report(1))
    reports.close()

    sent: list[StateReport] = []
    reports.open(sent.append)
    reports.close()
    assert sent == []


def test_it_can_travel_to_another_process():
    reports = StateReports()
    reports.open(print)

    assert pickle.loads(pickle.dumps(reports))._send is None


@pytest.mark.skipif(
    "fork" not in multiprocessing.get_all_start_methods(), reason="it takes a fork"
)
def test_a_forked_process_neither_sends_nor_waits_for_a_lock_that_was_held():
    sent: list[StateReport] = []
    reports = StateReports()
    reports.open(sent.append)

    def child():
        reports.put(report(1))
        reports.close()
        os._exit(len(sent))

    process = multiprocessing.get_context("fork").Process(target=child)
    with reports._changed:
        process.start()
    process.join(10)

    assert process.exitcode == 0
    reports.close()


class Alone(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.report_state(QueueState(1, 1))


def test_without_an_orchestrator_the_state_is_checked_and_not_sent():
    agent = Alone()
    messages: list[object] = []
    agent.send_message = messages.append  # type: ignore[method-assign]
    agent.start()
    agent.join(5)

    assert messages == [AgentStarted(), AgentReady(), AgentClosing()]
    with pytest.raises(TypeError, match="must be an instance of a dataclass"):
        agent.report_state({"pending": 1})  # type: ignore[arg-type]
