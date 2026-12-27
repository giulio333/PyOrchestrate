"""A Job says how far it got, over real orchestrators."""

from threading import Event, Thread
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from test.test_workload_lifecycle import wait_for


@pytest.fixture
def engine():
    orchestrator = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    orchestrator.start()
    try:
        yield orchestrator
    finally:
        orchestrator.shutdown()


class ProcessHalfway(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.report_progress(50)
        self.control_events.stop_event.wait(8)


def reporting(*values: float, then: str = "end") -> type[BaseThreadAgent]:
    """An agent that reports the values, then ends, fails or waits to be let."""

    class Reporting(BaseThreadAgent):
        reported = Event()
        release = Event()

        def execute(self):
            super().execute()
            for value in values:
                self.report_progress(value)
            self.reported.set()
            if then == "fail":
                raise RuntimeError("disk full")
            if then == "wait":
                assert self.release.wait(8)

    return Reporting


def ended(engine: Orchestrator, name: str = "job"):
    wait_for(lambda: engine.workload(name).result is not None)
    return engine.workload(name)


def test_the_percentage_is_in_the_snapshot_while_the_job_runs(engine):
    agent = reporting(10, 63.9, then="wait")
    engine.apply(JobSpec("job", AgentTemplate(agent)))

    wait_for(lambda: engine.workload("job").progress == 63)

    assert engine.workload("job").result is None
    agent.release.set()
    assert ended(engine).progress == 63


def test_a_process_agent_reports_too(engine):
    engine.apply(JobSpec("job", AgentTemplate(ProcessHalfway)))

    wait_for(lambda: engine.workload("job").progress == 50)

    engine.cancel("job")
    cancelled = ended(engine)
    assert cancelled.result is OutcomeKind.CANCELLED
    assert cancelled.progress == 50


def test_the_last_report_before_a_failure_is_kept(engine):
    agent = reporting(*range(64), then="fail")
    engine.apply(JobSpec("job", AgentTemplate(agent)))

    failed = ended(engine)

    assert failed.result is OutcomeKind.FAILED
    assert failed.progress == 63


def test_a_report_still_on_its_way_when_the_agent_ends_counts(engine, monkeypatch):
    handle = engine.message_router.on_progress

    def late(key, percent):
        time.sleep(0.3)  # The attempt is seen to have ended meanwhile.
        handle(key, percent)

    monkeypatch.setattr(engine.message_router, "on_progress", late)
    engine.apply(JobSpec("job", AgentTemplate(reporting(63, then="fail"))))

    assert ended(engine).progress == 63


def test_a_job_that_says_nothing_has_no_percentage(engine):
    engine.apply(JobSpec("job", AgentTemplate(reporting())))

    assert ended(engine).progress is None


def test_every_run_starts_without_a_percentage(engine):
    class Once(BaseThreadAgent):
        runs = 0
        release = Event()

        def execute(self):
            super().execute()
            type(self).runs += 1
            if self.runs == 1:
                self.report_progress(80)
            else:
                assert self.release.wait(8)

    engine.apply(JobSpec("job", AgentTemplate(Once)))
    assert ended(engine).progress == 80

    engine.run_job("job")
    wait_for(lambda: Once.runs == 2)

    assert engine.workload("job").progress is None
    Once.release.set()
    assert ended(engine).progress is None


def test_every_attempt_starts_without_a_percentage(engine):
    class Retried(BaseThreadAgent):
        def execute(self):
            super().execute()
            if self.runtime.attempt == 1:
                self.report_progress(80)
                raise RuntimeError("first")

    engine.apply(JobSpec("job", AgentTemplate(Retried), max_attempts=2))

    retried = ended(engine)

    assert retried.result is OutcomeKind.SUCCEEDED
    assert retried.progress is None


def test_a_deployment_has_no_percentage(engine):
    agent = reporting(40, then="wait")
    engine.apply(DeploymentSpec("app", AgentTemplate(agent), 1))
    wait_for(agent.reported.is_set)
    wait_for(lambda: engine.workload("app").ready == 1)

    assert engine.workload("app").progress is None
    agent.release.set()


def test_reports_are_not_events_of_the_history(engine):
    engine.apply(JobSpec("job", AgentTemplate(reporting(*range(101)))))
    ended(engine)

    events = engine.event_bus.event_store.last()

    assert not [item for item in events if "progress" in str(item).lower()]


def sent_by(*values) -> list[int]:
    """What an agent of an orchestrator sends for these reports."""
    sent: list[int] = []

    class Spy(BaseThreadAgent):
        def execute(self):
            super().execute()

        def send_message(self, msg):
            sent.append(msg.payload["progress"])

    agent = Spy()
    agent._attempt_key = object()  # type: ignore[assignment]
    for value in values:
        agent.report_progress(value)
    return sent


def test_only_a_change_of_the_whole_part_is_sent():
    assert sent_by(*(step / 1000 for step in range(100_001))) == list(range(101))


def test_a_value_outside_the_range_is_brought_inside():
    assert sent_by(-5, 10**400, float("-inf"), float("inf")) == [0, 100, 0, 100]


@pytest.mark.parametrize(
    "value, error",
    [
        (float("nan"), ValueError),
        ("50", TypeError),
        (None, TypeError),
        (True, TypeError),
    ],
)
def test_what_is_not_a_percentage_is_refused(value, error):
    with pytest.raises(error):
        sent_by(value)


def test_the_reports_of_several_threads_are_sent_in_the_order_they_count():
    sent: list[int] = []
    sending = Event()

    class Slow(BaseThreadAgent):
        def execute(self):
            super().execute()

        def send_message(self, msg):
            if msg.payload["progress"] == 99:
                sending.set()
                time.sleep(0.2)  # Room for the next report to go past it.
            sent.append(msg.payload["progress"])

    agent = Slow()
    agent._attempt_key = object()  # type: ignore[assignment]
    first = Thread(target=agent.report_progress, args=(99,))
    first.start()
    assert sending.wait(8)
    agent.report_progress(100)
    first.join()

    assert sent == [99, 100]


def test_outside_an_orchestrator_nothing_is_sent():
    class Alone(BaseThreadAgent):
        def execute(self):
            super().execute()

        def send_message(self, msg):
            raise AssertionError("nothing to tell and nobody to tell it to")

    Alone().report_progress(50)
