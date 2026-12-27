"""A `NonRecoverableException` ends a Job without any further attempt."""

import time

import pytest

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    LoopingThreadAgent,
    PeriodicThreadAgent,
)
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.base.exceptions import NonRecoverableException
from PyOrchestrate.core.orchestrator.orchestrator import RunMode


class MissingFile(NonRecoverableException):
    pass


class Quiet(BaseThreadAgent):
    def execute(self):
        super().execute()


class InInit(Quiet):
    def __init__(self, name=None, **kwargs):
        super().__init__(name=name, **kwargs)
        raise NonRecoverableException("no file")


class InSetup(Quiet):
    def setup(self):
        super().setup()
        raise NonRecoverableException("no file")


class InExecute(BaseThreadAgent):
    def execute(self):
        super().execute()
        raise NonRecoverableException("no file")


class InExecuteProcess(BaseProcessAgent):
    def execute(self):
        super().execute()
        raise NonRecoverableException("no file " + "é" * 150)


class InCycle(LoopingThreadAgent):
    def cycle(self):
        super().cycle()
        raise NonRecoverableException("no file")


class InRunner(PeriodicThreadAgent):
    def runner(self):
        super().runner()
        raise NonRecoverableException("no file")


class InClose(Quiet):
    def on_close(self):
        raise NonRecoverableException("no file")


class Subclass(Quiet):
    def setup(self):
        super().setup()
        raise MissingFile("no file")


def orchestrator():
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    return engine


@pytest.mark.parametrize(
    "agent_type",
    [
        InInit,
        InSetup,
        InExecute,
        InExecuteProcess,
        InCycle,
        InRunner,
        InClose,
        Subclass,
    ],
)
def test_job_is_not_tried_again(agent_type):
    engine = orchestrator()
    engine.apply(JobSpec("job", agent_type, max_attempts=2))
    engine.join()
    job = engine.workload("job")
    assert job.result is OutcomeKind.FAILED
    assert job.attempts_started == 1
    assert "no file" in job.reason


def test_job_can_be_run_again_by_hand():
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, run_mode=RunMode.DAEMON)
    )
    engine.start()
    try:
        engine.apply(JobSpec("job", InSetup, max_attempts=2))
        wait_for(lambda: engine.workload("job").result is OutcomeKind.FAILED)
        engine.run_job("job")
        wait_for(lambda: engine.workload("job").result is OutcomeKind.FAILED)
        assert engine.workload("job").runs_started == 2
    finally:
        engine.shutdown()


def test_deployment_still_replaces_the_replica():
    engine = orchestrator()
    try:
        engine.apply(DeploymentSpec("app", InSetup, replicas=1))
        wait_for(lambda: engine.workload("app").attempts_started >= 2)
    finally:
        engine.shutdown()


def wait_for(condition, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.02)
