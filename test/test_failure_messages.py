"""A failure names the class of its exception, wherever the agent raised it."""

from contextlib import contextmanager, suppress
import time

from loguru import logger
import pytest

from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseThreadAgent, LoopingThreadAgent
from PyOrchestrate.core.orchestrator.orchestrator import RunMode


class BreaksInInit(BaseThreadAgent):
    def __init__(self, name=None, **kwargs):
        super().__init__(name=name, **kwargs)
        raise KeyError("host")

    def execute(self):
        super().execute()


class BreaksInSetup(BaseThreadAgent):
    def setup(self):
        super().setup()
        raise KeyError("host")

    def execute(self):
        super().execute()


class BreaksOnStop(LoopingThreadAgent):
    class Config(LoopingThreadAgent.Config):
        min_interval = 0.02

    config: Config

    def cycle(self):
        super().cycle()

    def on_stop(self):
        raise KeyError("host")


@contextmanager
def errors_logged():
    """Collect the errors logged from now on: an Orchestrator resets the sinks."""
    found: list[str] = []
    sink = logger.add(lambda line: found.append(line.record["message"]), level="ERROR")
    try:
        yield found
    finally:
        with suppress(ValueError):
            logger.remove(sink)


def new_engine(**settings):
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, **settings)
    )
    engine.start()
    return engine


@pytest.mark.parametrize(
    "agent_type, said",
    [
        (BreaksInInit, "Failed to start agent 'job': KeyError: 'host'"),
        (BreaksInSetup, "[job] Lifecycle failed: KeyError: 'host'"),
    ],
)
def test_reason_and_log_name_the_exception(agent_type, said):
    engine = new_engine()
    with errors_logged() as messages:
        engine.apply(JobSpec("job", agent_type))
        engine.join()
    assert engine.workload("job").reason == "KeyError: 'host'"
    assert said in messages


def test_a_failing_on_stop_names_the_exception():
    engine = new_engine(run_mode=RunMode.DAEMON)
    try:
        with errors_logged() as messages:
            engine.apply(JobSpec("job", BreaksOnStop))
            wait_for(lambda: engine.workload("job").ready == 1)
            engine.cancel("job")
            wait_for(lambda: "Failed to stop 'job': KeyError: 'host'" in messages)
    finally:
        engine.shutdown()


def wait_for(condition, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.02)
