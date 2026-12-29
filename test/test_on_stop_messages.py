"""What an agent sends from `on_stop()`, and from everywhere else."""

import multiprocessing
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

from PyOrchestrate import AgentTemplate, JobSpec
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    LoopingProcessAgent,
    PeriodicProcessAgent,
)
from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.messages import Heartbeat
from PyOrchestrate.core.utilities.agent_line import AgentHub
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for

RUNNER = Path(__file__).with_name("on_stop_runner.py")
METHODS = [
    method
    for method in ("spawn", "fork", "forkserver")
    if method in multiprocessing.get_all_start_methods()
]


@pytest.mark.parametrize("method", METHODS)
def test_on_stop_does_not_break_a_large_answer_in_progress(method, tmp_path):
    result = subprocess.run(
        [sys.executable, str(RUNNER), method, str(tmp_path)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=90,
        cwd=tmp_path,
    )

    assert result.returncode == 0, result.stderr[-4000:]
    assert result.stdout.splitlines() == [
        "answer: 20000000 characters",
        "unreadable: 0",
        "heartbeats: 0",
        "service call: [503]",
        "Heartbeat not sent: on_stop() of a process agent runs outside the agent. "
        "Send from on_close() instead. The next messages sent from here are dropped "
        "without a warning.",
    ]


class ReportsWhenStopped:
    """Says 20 while it works and 70 in `on_stop()`."""

    def execute(self):
        super().execute()
        self.report_progress(20)
        self.control_events.stop_event.wait(20)

    def on_stop(self):
        super().on_stop()
        self.report_progress(70)


class ReportsWhenClosing(ReportsWhenStopped):
    def on_close(self):
        super().on_close()
        self.report_progress(90)


class InThread(ReportsWhenStopped, BaseThreadAgent):
    pass


class InProcess(ReportsWhenStopped, BaseProcessAgent):
    pass


class ClosingThread(ReportsWhenClosing, BaseThreadAgent):
    pass


class ClosingProcess(ReportsWhenClosing, BaseProcessAgent):
    pass


class Looping(LoopingProcessAgent):
    def cycle(self):
        super().cycle()
        self.report_progress(20)

    def on_stop(self):
        super().on_stop()
        self.report_progress(70)


class Periodic(PeriodicProcessAgent):
    class Config(PeriodicProcessAgent.Config):
        execution_interval = 0.01

    config: Config

    def runner(self):
        super().runner()
        self.report_progress(20)

    def on_stop(self):
        super().on_stop()
        self.report_progress(70)


@pytest.mark.parametrize(
    "agent, last",
    [
        (InThread, 70),
        (InProcess, 20),
        (Looping, 20),
        (Periodic, 20),
        (ClosingThread, 90),
        (ClosingProcess, 90),
    ],
)
def test_last_progress_of_a_job_that_is_cancelled(agent, last):
    with running_engine() as engine:
        engine.apply(JobSpec("job", AgentTemplate(agent)))
        wait_for(lambda: engine.workload("job").progress == 20)

        engine.cancel("job")

        wait_for(lambda: engine.workload("job").result is not None)
        assert engine.workload("job").progress == last


class StopsItself(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.stop()

    def on_stop(self):
        super().on_stop()
        self.report_progress(70)


def test_on_stop_can_send_when_the_agent_stops_itself():
    with running_engine() as engine:
        engine.apply(JobSpec("job", AgentTemplate(StopsItself)))

        wait_for(lambda: engine.workload("job").result is not None)

        assert engine.workload("job").progress == 70


def test_a_process_agent_can_send_before_it_starts():
    key = AttemptKey(uuid4(), 1)
    hub = AgentHub()
    try:
        agent = InProcess(name="early", link=hub.open(key))
        agent.send_message(Heartbeat())

        assert wait_for(lambda: hub.receive(1)) == (key, Heartbeat())
    finally:
        hub.close()
