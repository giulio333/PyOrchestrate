from threading import Barrier, Event

import time
from pathlib import Path

import pytest

from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator
from PyOrchestrate.core.agent.base_agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.agent.periodic_agent import (
    PeriodicProcessAgent,
    PeriodicThreadAgent,
)
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.workloads.spec import AgentTemplate, DeploymentSpec, JobSpec


class Finite(BaseThreadAgent):
    def execute(self):
        super().execute()


class Failing(BaseThreadAgent):
    def execute(self):
        super().execute()
        raise RuntimeError("failed")


class FailsOnDemand(BaseThreadAgent):
    crash = Event()

    def execute(self):
        super().execute()
        while not self.control_events.stop_event.is_set():
            if self.crash.wait(0.05):
                self.crash.clear()
                raise RuntimeError("failed on demand")


class CountRuns:
    def runner(self):
        with Path(self.config.path).open("a") as stream:
            stream.write("iteration\n")


class CountThread(CountRuns, PeriodicThreadAgent):
    class Config(PeriodicThreadAgent.Config):
        path: Path


class CountProcess(CountRuns, PeriodicProcessAgent):
    class Config(PeriodicProcessAgent.Config):
        path: Path


class RecordAttempt:
    def execute(self):
        super().execute()
        self.attempt = "a name of the user's own"
        with Path(self.config.path).open("a") as stream:
            stream.write(f"{self.runtime.attempt}\n")
        if self.runtime.attempt < 2:
            raise RuntimeError("not yet")


class RecordThread(RecordAttempt, BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        path: Path


class RecordProcess(RecordAttempt, BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        path: Path


def wait_for(predicate, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(0.01)
    raise AssertionError("condition did not become true")


@pytest.fixture
def engine():
    orchestrator = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=1)
    )
    orchestrator.start()
    try:
        yield orchestrator
    finally:
        orchestrator.shutdown()


def test_the_agent_class_alone_runs_as_a_job_and_as_a_deployment(engine):
    engine.worker_pool.max_workers = 2

    class Waiting(BaseThreadAgent):
        def execute(self):
            super().execute()
            self.control_events.stop_event.wait(8)

    job = engine.apply(JobSpec("job", Finite))
    engine.apply(DeploymentSpec("app", Waiting, replicas=1))

    wait_for(lambda: engine.workload("job").result is OutcomeKind.SUCCEEDED)
    wait_for(lambda: engine.workload("app").ready == 1)
    # The same Job as the one written with a template.
    same = engine.apply(JobSpec("job", AgentTemplate(Finite)))
    assert same.workload_id == job.workload_id


def test_deployment_replaces_once_without_join(engine):
    engine.worker_pool.max_workers = 2
    first_batch = Barrier(3)
    release = Event()
    replacements = Event()

    class Replica(BaseThreadAgent):
        def execute(self):
            super().execute()
            if self.generation_id == 1 and not release.is_set():
                first_batch.wait(5)
                assert release.wait(5)
            else:
                replacements.set()
                self.control_events.stop_event.wait(5)

    try:
        engine.apply(DeploymentSpec("app", AgentTemplate(Replica), 3))
        first_batch.wait(5)
        wait_for(lambda: engine.workload("app").active == 2)
        assert engine.workload("app").queued == 1
        release.set()
        assert replacements.wait(5)
        wait_for(lambda: engine.workload("app").attempts_started == 4)
        assert engine.worker_pool.occupied_count == 2
    finally:
        release.set()
        assert engine.scale("app", 0).desired_replicas == 0


@pytest.mark.parametrize("agent", [CountThread, CountProcess])
def test_job_periodic_success_is_terminal_and_apply_is_idempotent(
    engine, agent, tmp_path
):
    path = tmp_path / "count"
    spec = JobSpec(
        "job",
        AgentTemplate(
            agent, agent.Config(path=path, limit=10, execution_interval=0.01)
        ),
    )
    first = engine.apply(spec)
    wait_for(lambda: engine.workload("job").result is OutcomeKind.SUCCEEDED)
    assert engine.apply(spec).attempts_started == 1
    assert path.read_text().splitlines() == ["iteration"] * 10
    # Another agent is for the next run: the last one keeps its result.
    edited = engine.apply(JobSpec("job", AgentTemplate(Finite)))
    assert (edited.workload_id, edited.edited_since_run) == (first.workload_id, True)
    assert (edited.result, edited.attempts_started) == (OutcomeKind.SUCCEEDED, 1)


def test_stop_on_empty_waits_for_backoff_and_shutdown_revokes_retry(engine):
    now = [100.0]
    engine._controller._clock = lambda: now[0]
    engine.apply(JobSpec("retry", AgentTemplate(Failing), 2))
    wait_for(lambda: engine.workload("retry").next_retry_delay is not None)
    engine._arm_auto_exit()
    assert not engine._controller.closed.is_set()
    assert engine.worker_pool.occupied_count == 0
    engine.shutdown()
    now[0] += 10
    engine._controller.wake()
    assert engine.workload("retry").result is OutcomeKind.CANCELLED
    assert engine.workload("retry").attempts_started == 1


def test_ready_before_launch_ack_counts_attempt_once(engine):
    from PyOrchestrate.core.capabilities import capability

    release_ack = Event()
    ready = Event()

    class EarlyReady(BaseThreadAgent):
        def start(self):
            super().start()
            assert release_ack.wait(5)

        def execute(self):
            super().execute()
            self.control_events.stop_event.wait(5)

        @capability(description="Read a test value")
        def value(self) -> str:
            return "ready"

    from PyOrchestrate.core.utilities.event import OrchestratorEvent

    engine.register_event(OrchestratorEvent.AGENT_READY, lambda agent_name: ready.set())
    try:
        engine.apply(DeploymentSpec("app", AgentTemplate(EarlyReady), 1))
        assert ready.wait(5)
        status = engine.workload("app")
        assert (status.starting, status.active, status.ready) == (1, 0, 0)
        assert not engine.capability_broker.is_ready("app")
    finally:
        release_ack.set()
    wait_for(lambda: engine.workload("app").ready == 1)
    assert engine.capability_broker.is_ready("app")
    assert engine.workload("app").attempts_started == 1


class Held(BaseThreadAgent):
    entered = Event()
    release = Event()

    def execute(self):
        super().execute()
        self.entered.set()
        assert self.release.wait(8)


def test_scale_zero_before_slot_release_prevents_start(engine):
    Held.entered.clear()
    Held.release.clear()
    try:
        engine.apply(JobSpec("held", AgentTemplate(Held)))
        assert Held.entered.wait(5)
        assert engine.apply(DeploymentSpec("app", AgentTemplate(Finite), 1)).queued == 1
        assert engine.scale("app", 0).queued == 0
    finally:
        Held.release.set()
    wait_for(lambda: engine.workload("held").result is OutcomeKind.SUCCEEDED)
    assert engine.workload("app").attempts_started == 0


def test_scale_zero_after_admission_stops_the_admitted_attempt(engine):
    Held.entered.clear()
    Held.release.clear()
    try:
        engine.apply(DeploymentSpec("app", AgentTemplate(Held), 1))
        assert Held.entered.wait(5)
        assert engine.scale("app", 0).stopping == 1
        assert engine.worker_pool.occupied_count == 1
    finally:
        Held.release.set()
    wait_for(lambda: engine.worker_pool.occupied_count == 0)
    assert engine.workload("app").attempts_started == 1


def test_cancel_linearizes_against_recorded_success(engine):
    Held.entered.clear()
    Held.release.clear()
    try:
        engine.apply(JobSpec("held", AgentTemplate(Held)))
        assert Held.entered.wait(5)
        assert engine.cancel("held").stopping == 1
    finally:
        Held.release.set()
    wait_for(lambda: engine.workload("held").result is OutcomeKind.CANCELLED)
    engine.apply(JobSpec("finite", AgentTemplate(Finite)))
    wait_for(lambda: engine.workload("finite").result is OutcomeKind.SUCCEEDED)
    assert engine.cancel("finite").result is OutcomeKind.SUCCEEDED


def test_pending_job_is_admitted_ahead_of_new_replacement(engine):
    Held.entered.clear()
    Held.release.clear()
    try:
        engine.apply(DeploymentSpec("app", AgentTemplate(Held), 1))
        assert Held.entered.wait(5)
        assert engine.apply(JobSpec("other", AgentTemplate(Finite))).queued == 1
    finally:
        Held.release.set()
    wait_for(lambda: engine.workload("other").result is OutcomeKind.SUCCEEDED)
    engine.scale("app", 0)


def test_uninspectable_event_callback_does_not_strand_the_controller(engine):
    from PyOrchestrate.core.utilities.event import OrchestratorEvent

    engine.register_event(OrchestratorEvent.AGENT_REGISTERED, dict)
    engine.register_event(OrchestratorEvent.AGENT_TERMINATED, dict)
    engine.apply(JobSpec("finite", AgentTemplate(Finite)))
    wait_for(lambda: engine.workload("finite").result is OutcomeKind.SUCCEEDED)
    assert engine.worker_pool.occupied_count == 0


@pytest.mark.slow
@pytest.mark.parametrize("agent", [RecordThread, RecordProcess])
def test_attempt_counts_the_runs_of_a_job_from_one(engine, agent, tmp_path):
    path = tmp_path / "attempts"
    config = agent.Config(path=path)
    engine.apply(JobSpec("job", AgentTemplate(agent, config), max_attempts=2))
    wait_for(lambda: engine.workload("job").result is OutcomeKind.SUCCEEDED)
    assert path.read_text().splitlines() == ["1", "2"]

    engine.run_job("job")
    wait_for(lambda: engine.workload("job").result is OutcomeKind.SUCCEEDED)
    assert path.read_text().splitlines() == ["1", "2", "1", "2"]


def test_runtime_is_read_only_and_has_no_attempt_without_an_orchestrator():
    agent = Finite()
    assert agent.runtime.attempt == 0
    with pytest.raises(AttributeError):
        agent.runtime.attempt = 5
    with pytest.raises(AttributeError):
        agent.runtime = None


def test_ten_minutes_of_healthy_running_start_the_backoff_over(engine):
    now = [100.0]
    engine._controller._clock = lambda: now[0]
    engine.apply(DeploymentSpec("app", FailsOnDemand, replicas=1))

    def fail_after(healthy):
        wait_for(lambda: engine.workload("app").ready == 1)
        now[0] += healthy
        FailsOnDemand.crash.set()
        delay = wait_for(lambda: engine.workload("app").next_retry_delay)
        now[0] += delay
        engine._controller.wake()
        return delay

    assert fail_after(0) == 1
    assert fail_after(599) == 2
    assert fail_after(600) == 1
    assert fail_after(0) == 2
