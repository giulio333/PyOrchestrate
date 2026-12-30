"""`Orchestrator.wait`: the end of a Job, the readiness of a Deployment."""

from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event
from time import monotonic

import pytest

from PyOrchestrate import DeploymentSpec, JobSpec, OutcomeKind
from PyOrchestrate.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import AttemptOutcome
from PyOrchestrate.core.orchestrator.runtime_monitor import TerminalAttempt
from PyOrchestrate.core.workloads.spec import prepare_spec
from test.test_internal_service import running_engine
from test.test_workload_controller import controller, fake  # noqa: F401
from test.test_workload_lifecycle import wait_for


class Quick(BaseThreadAgent):
    def execute(self):
        super().execute()


class QuickProcess(BaseProcessAgent):
    def execute(self):
        super().execute()


class Fails(BaseThreadAgent):
    def execute(self):
        super().execute()
        raise ValueError("no")


class Endless(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class NeverReady(Endless):
    def setup(self):
        super().setup()
        raise ConnectionError("db down")


@pytest.fixture
def engine():
    with running_engine(max_workers=3) as orchestrator:
        yield orchestrator


@pytest.fixture
def waiting():
    """Wait in another thread, as the main program does while others work."""
    with ThreadPoolExecutor(4) as pool:

        def start(owner, name, timeout=20):
            waits = owner._waits if hasattr(owner, "_waits") else None
            waits = waits or owner._controller._waits
            before = len(waits._waits)
            future = pool.submit(owner.wait, name, timeout)
            wait_for(lambda: future.done() or len(waits._waits) > before)
            return future

        yield start


@pytest.mark.parametrize("agent", [Quick, QuickProcess])
def test_wait_returns_the_job_once_it_has_ended(engine, agent):
    started = engine.apply(JobSpec("job", agent))

    ended = engine.wait("job", timeout=20)

    assert ended.result is OutcomeKind.SUCCEEDED
    assert ended.workload_id == started.workload_id
    assert engine.wait("job") == ended  # It had ended already.


def test_a_failure_is_a_result(engine):
    engine.apply(JobSpec("job", Fails))
    ended = engine.wait("job", timeout=20)
    assert (ended.result, ended.reason) == (OutcomeKind.FAILED, "ValueError: no")


def test_wait_returns_the_deployment_once_its_replicas_are_ready(engine):
    engine.apply(DeploymentSpec("app", Endless, 2))
    assert engine.wait("app", timeout=20).ready == 2

    engine.scale("app", 3)
    assert engine.wait("app", timeout=20).ready == 3

    engine.scale("app", 0)
    assert engine.wait("app", timeout=20).desired_replicas == 0


def test_a_job_that_was_never_run_has_no_end(engine):
    engine.apply(JobSpec("job", Quick, start="manual"))
    with pytest.raises(ValueError, match="'job' has never been run"):
        engine.wait("job")

    engine.run_job("job")
    assert engine.wait("job", timeout=20).result is OutcomeKind.SUCCEEDED


def test_an_unknown_name_is_refused(engine):
    with pytest.raises(KeyError, match="nobody"):
        engine.wait("nobody")


def test_a_timeout_tells_the_reason(engine):
    engine.apply(DeploymentSpec("broken", NeverReady, 1))
    wait_for(lambda: engine.workload("broken").reason is not None)
    engine.apply(DeploymentSpec("later", Endless, 1, depends_on=["broken"]))
    engine.apply(JobSpec("long", Endless))

    with pytest.raises(TimeoutError) as error:
        engine.wait("broken", timeout=0.1)
    assert str(error.value) == (
        "'broken' has 0 of 1 replicas ready after 0.1 s: ConnectionError: db down"
    )
    with pytest.raises(TimeoutError, match="after 0.1 s: 'broken' is not ready"):
        engine.wait("later", timeout=0.1)
    with pytest.raises(TimeoutError, match="'long' has not ended after 0.1 s$"):
        engine.wait("long", timeout=0.1)
    assert engine._controller._waits._waits == []


def test_a_timeout_tells_that_there_is_no_slot(engine):
    engine.apply(DeploymentSpec("app", Endless, 4))
    wait_for(lambda: engine.workload("app").ready == 3)
    with pytest.raises(TimeoutError, match="3 of 4 .*: it waits for a worker slot"):
        engine.wait("app", timeout=0.1)


def test_a_workload_removed_meanwhile_ends_the_wait(engine, waiting):
    engine.apply(DeploymentSpec("app", NeverReady, 1))
    wait = waiting(engine, "app")
    engine.remove("app")
    with pytest.raises(KeyError, match="app"):
        wait.result(20)


def test_a_shutdown_ends_every_wait(engine, waiting):
    engine.apply(DeploymentSpec("app", NeverReady, 1))
    engine.apply(JobSpec("job", Endless))
    app, job = waiting(engine, "app"), waiting(engine, "job")

    engine.shutdown()

    with pytest.raises(RuntimeError, match="shutting down"):
        app.result(20)
    assert job.result(20).result is OutcomeKind.CANCELLED
    # Afterwards too, on what is left.
    assert engine.wait("job").result is OutcomeKind.CANCELLED
    with pytest.raises(RuntimeError, match="shutting down"):
        engine.wait("app")


def test_a_wait_goes_on_when_join_closes_the_orchestrator(engine, waiting):
    engine.apply(JobSpec("job", Quick, depends_on=["gate"]))
    wait = waiting(engine, "job")
    engine.apply(JobSpec("gate", Quick))
    engine.join()
    assert wait.result(20).result is OutcomeKind.SUCCEEDED


def _end(controller, fake, outcome=OutcomeKind.SUCCEEDED):  # noqa: F811
    controller.terminal(TerminalAttempt(fake.live.pop(), AttemptOutcome(outcome)))


def test_a_run_that_starts_again_at_once_is_not_missed(
    controller, fake, waiting  # noqa: F811
):
    """Nobody can look between the end of a run and the start of the next one."""
    job = prepare_spec(JobSpec("job", Quick))
    first = controller.apply(job)
    wait: Future = waiting(controller, "job")
    hold, held = Event(), Event()
    controller._inbox.put(lambda: (held.set(), hold.wait(20)))
    assert held.wait(5)
    # Both are in line before the controller goes on.
    _end(controller, fake)
    with ThreadPoolExecutor(1) as pool:
        ticket = pool.submit(controller.job_to_run, "job")
        hold.set()
        second = controller.run_job(job, ticket.result(5))

    assert second.workload_id != first.workload_id
    ended = wait.result(5)
    assert ended.workload_id == first.workload_id
    assert ended.result is OutcomeKind.SUCCEEDED


def test_many_wait_for_the_same_workload(engine, waiting):
    engine.apply(JobSpec("job", Endless))
    waits = [waiting(engine, "job") for _ in range(4)]
    engine.cancel("job")
    started = monotonic()
    assert {wait.result(20).result for wait in waits} == {OutcomeKind.CANCELLED}
    assert monotonic() - started < 10
