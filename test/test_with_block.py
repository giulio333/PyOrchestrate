"""`with Orchestrator() as orchestrator`: it starts, then waits or stops."""

from time import monotonic

import pytest

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator, OutcomeKind, RunMode
from PyOrchestrate.agent import BaseProcessAgent, BaseThreadAgent


class Quick(BaseThreadAgent):
    def execute(self):
        super().execute()


class Endless(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


def quiet(**settings) -> Orchestrator:
    return Orchestrator(Orchestrator.Config(enable_command_interface=False, **settings))


def alive(orchestrator: Orchestrator) -> list[str]:
    return [agent.name for agent in orchestrator.memory.agents if agent.is_alive()]


def test_the_block_waits_for_the_jobs():
    with quiet() as orchestrator:
        assert orchestrator.apply(JobSpec("job", Quick)).result is None

    assert orchestrator.workload("job").result is OutcomeKind.SUCCEEDED
    with pytest.raises(RuntimeError, match="admissions are closed"):
        orchestrator.apply(JobSpec("late", Quick))


@pytest.mark.parametrize("mode", RunMode)
def test_a_shutdown_in_the_block_ends_it(mode):
    with quiet(run_mode=mode) as orchestrator:
        orchestrator.apply(DeploymentSpec("app", Endless, 1))
        assert orchestrator.wait("app", timeout=20).ready == 1
        assert orchestrator.shutdown() == []
    assert alive(orchestrator) == []


@pytest.mark.parametrize("error", [KeyError, KeyboardInterrupt, SystemExit])
def test_an_exception_stops_the_agents_and_goes_on(error):
    started = monotonic()
    with pytest.raises(error, match="mine"):
        with quiet() as orchestrator:
            orchestrator.apply(DeploymentSpec("app", Endless, 1))
            orchestrator.wait("app", timeout=20)
            raise error("mine")
    assert alive(orchestrator) == []
    assert monotonic() - started < 15


def test_a_failed_start_releases_what_was_opened(monkeypatch):
    orchestrator = quiet()

    def fail():
        raise OSError("no port for the gateway")

    monkeypatch.setattr(orchestrator, "_start_gateway", fail)
    with pytest.raises(OSError, match="no port"):
        with orchestrator:
            pytest.fail("the block must not run")

    assert orchestrator._shutdown_completed


def test_a_block_can_take_an_orchestrator_that_has_started():
    orchestrator = quiet()
    orchestrator.start()
    orchestrator.apply(JobSpec("job", Quick))
    with orchestrator as same:
        assert same is orchestrator
    assert orchestrator.workload("job").result is OutcomeKind.SUCCEEDED


def test_a_closed_orchestrator_does_not_start_again():
    with quiet() as orchestrator:
        pass
    with pytest.raises(RuntimeError, match="runs once: create another one"):
        with orchestrator:
            pytest.fail("the block must not run")


def test_apply_before_start_says_what_to_do():
    orchestrator = quiet()
    try:
        with pytest.raises(RuntimeError, match=r"call start\(\) first, or work in a"):
            orchestrator.apply(JobSpec("job", Quick))
    finally:
        orchestrator.shutdown()
