"""When a periodic agent waits: between two runs, never after the last one."""

import multiprocessing
import threading
import time

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator, OutcomeKind
from PyOrchestrate.agent import PeriodicProcessAgent, PeriodicThreadAgent

INTERVAL = 0.2
# A timed wait may end a little early.
TOLERANCE = 0.03
ENDLESS = 60
"""An interval that no test waits for."""


class RecordingThread(PeriodicThreadAgent):
    """Note when each run starts, in seconds from the start of the timer."""

    def setup(self):
        super().setup()
        self.began = self.timer.next_time
        self.starts: list[float] = []
        self.ran = threading.Event()

    def runner(self):
        super().runner()
        self.starts.append(time.perf_counter() - self.began)
        self.ran.set()


class RecordingProcess(PeriodicProcessAgent):
    def setup(self):
        super().setup()
        self.began = self.timer.next_time

    def runner(self):
        super().runner()
        self.sink.put(time.perf_counter() - self.began)


class IdleThread(PeriodicThreadAgent):
    def runner(self):
        super().runner()


class IdleProcess(PeriodicProcessAgent):
    def runner(self):
        super().runner()


def ends_alone(agent, timeout=10) -> bool:
    """Tell whether a started agent ends without being asked to stop."""
    agent.join(timeout)
    ended = not agent.is_alive()
    agent.stop()
    agent.join(10)
    return ended


def wait_for(condition, timeout=10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition did not become true"
        time.sleep(0.01)


def assert_on_schedule(starts) -> None:
    """Check that no run came before its time.

    The timer keeps a schedule, so a run that starts late shortens the time to the
    next one: the gaps between them say less.
    """
    for index, started in enumerate(starts):
        assert started >= index * INTERVAL - TOLERANCE


@pytest.mark.parametrize("agent_class", [IdleThread, IdleProcess])
def test_a_job_ends_with_its_last_run(agent_class):
    config = agent_class.Config(limit=1, execution_interval=ENDLESS)
    orchestrator = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    orchestrator.start()
    try:
        orchestrator.apply(JobSpec("report", AgentTemplate(agent_class, config)))
        wait_for(lambda: orchestrator.workload("report").result is not None)
        assert orchestrator.workload("report").result is OutcomeKind.SUCCEEDED
    finally:
        orchestrator.shutdown()


def test_the_runs_of_a_thread_keep_their_interval():
    agent = RecordingThread(
        config=RecordingThread.Config(limit=4, execution_interval=INTERVAL)
    )
    agent.start()
    assert ends_alone(agent)
    assert len(agent.starts) == 4
    assert_on_schedule(agent.starts)


def test_the_runs_of_a_process_keep_their_interval():
    sink = multiprocessing.Queue()
    agent = RecordingProcess(
        config=RecordingProcess.Config(limit=3, execution_interval=INTERVAL),
        sink=sink,
    )
    agent.start()
    starts = [sink.get(timeout=10) for _ in range(3)]
    assert ends_alone(agent)
    assert_on_schedule(starts)


def test_a_longer_min_interval_still_counts():
    agent = RecordingThread(
        config=RecordingThread.Config(
            limit=3, execution_interval=0.01, min_interval=INTERVAL
        )
    )
    agent.start()
    assert ends_alone(agent)
    assert len(agent.starts) == 3
    assert_on_schedule(agent.starts)


@pytest.mark.parametrize("limit", [-1, 2])
def test_a_stop_interrupts_the_wait_between_runs(limit):
    agent = RecordingThread(
        config=RecordingThread.Config(limit=limit, execution_interval=ENDLESS)
    )
    agent.start()
    assert agent.state_events.ready_event.wait(5)
    assert agent.ran.wait(5)
    agent.stop()
    agent.join(5)
    assert not agent.is_alive()
    assert len(agent.starts) == 1
