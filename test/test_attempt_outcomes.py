"""Lifecycle outcomes produced by real thread and process agents."""

from pathlib import Path
import re
import subprocess
import sys
import threading

from loguru import logger
import pytest

from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.agent.looping_agent import LoopingProcessAgent
from PyOrchestrate.core.agent.periodic_agent import PeriodicThreadAgent
from PyOrchestrate.core.base.exceptions import NonRecoverableException
from test.processes import KILLED


class RecordingWriter:
    def __init__(self, path: Path):
        self.path = path

    def publish(self, outcome):
        with self.path.open("a") as sink:
            sink.write(f"{outcome.kind.value}|{outcome.reason or ''}\n")

    def close(self):
        pass


class CleanThread(BaseThreadAgent):
    def execute(self):
        pass


class CleanProcess(BaseProcessAgent):
    def execute(self):
        pass


class RuntimeErrorProcess(BaseProcessAgent):
    def execute(self):
        raise RuntimeError("é" * 150)


class BadCycleProcess(LoopingProcessAgent):
    def cycle(self):
        raise NonRecoverableException("bad cycle")


class BadCleanupThread(CleanThread):
    def on_close(self):
        raise ValueError("bad cleanup")


class WaitThread(BaseThreadAgent):
    def execute(self):
        self.entered.set()
        self.control_events.stop_event.wait(5)


class PeriodicCounter(PeriodicThreadAgent):
    calls = 0

    def runner(self):
        self.calls += 1


def assert_outcome(agent, path, status, reason=""):
    agent.join(8)
    if agent.is_alive() and isinstance(agent, BaseProcessAgent):
        agent.terminate()
        agent.join(2)
        pytest.fail("process agent did not complete")
    assert not agent.is_alive()
    observed, detail = path.read_text().strip().split("|", 1)
    assert observed == status
    assert reason in detail
    assert len(detail.encode()) <= 120


@pytest.mark.parametrize("agent_type", [CleanThread, CleanProcess, PeriodicCounter])
def test_normal_completion_reports_success(agent_type, tmp_path):
    path = tmp_path / "outcome"
    kwargs = (
        {"config": PeriodicCounter.Config(limit=10, execution_interval=0.01)}
        if agent_type is PeriodicCounter
        else {}
    )
    agent = agent_type(outcome_writer=RecordingWriter(path), **kwargs)
    agent.start()
    assert_outcome(agent, path, "succeeded")
    if isinstance(agent, PeriodicCounter):
        assert agent.calls == 10


def test_runtime_error_reports_failure(tmp_path):
    path = tmp_path / "outcome"
    agent = RuntimeErrorProcess(outcome_writer=RecordingWriter(path))
    agent.start()
    assert_outcome(agent, path, "failed", "RuntimeError")
    assert agent.exitcode == 0


def test_nonrecoverable_cycle_reports_failure(tmp_path):
    path = tmp_path / "outcome"
    agent = BadCycleProcess(outcome_writer=RecordingWriter(path))
    agent.start()
    assert_outcome(agent, path, "failed", "bad cycle")


def test_cleanup_error_reports_failure(tmp_path):
    path = tmp_path / "outcome"
    agent = BadCleanupThread(outcome_writer=RecordingWriter(path))
    agent.start()
    assert_outcome(agent, path, "failed", "bad cleanup")
    assert agent.state_events.close_event.is_set()


def test_cooperative_stop_reports_cancelled(tmp_path):
    path = tmp_path / "outcome"
    entered = threading.Event()
    agent = WaitThread(outcome_writer=RecordingWriter(path), entered=entered)
    agent.start()
    try:
        assert entered.wait(3)
    finally:
        agent.stop()
    assert_outcome(agent, path, "cancelled")


def test_nonrecoverable_error_does_not_wait_for_the_interval(tmp_path):
    class Broken(PeriodicCounter):
        def runner(self):
            raise NonRecoverableException("bad runner")

    path = tmp_path / "outcome"
    agent = Broken(
        outcome_writer=RecordingWriter(path),
        config=Broken.Config(execution_interval=30),
    )
    agent.start()
    assert_outcome(agent, path, "failed", "bad runner")


def test_cleanup_failure_preserves_first_error(tmp_path):
    class TwoFailures(BadCleanupThread):
        def execute(self):
            raise RuntimeError("execution broke first")

    path = tmp_path / "outcome"
    agent = TwoFailures(outcome_writer=RecordingWriter(path))
    agent.start()
    assert_outcome(agent, path, "failed", "execution broke first")
    assert agent.state_events.close_event.is_set()


def test_plugin_cleanup_error_fails_attempt_and_all_finalizers_run(tmp_path):
    class Finalizer:
        def __init__(self, fails=False):
            self.fails = fails
            self.finalized = False

        def set_owner(self, owner):
            pass

        def initialize(self):
            pass

        def finalize(self):
            self.finalized = True
            if self.fails:
                raise RuntimeError("plugin cleanup failed")

    path = tmp_path / "outcome"
    failing, other = Finalizer(fails=True), Finalizer()
    agent = CleanThread(
        plugin=CleanThread.Plugin(failing=failing, other=other),
        outcome_writer=RecordingWriter(path),
    )
    agent.start()
    assert_outcome(agent, path, "failed", "plugin cleanup failed")
    assert failing.finalized and other.finalized


class StartupPlugin:
    def __init__(self, trace, name, *, fail_init=False, fail_cleanup=False):
        self.trace = trace
        self.name = name
        self.fail_init = fail_init
        self.fail_cleanup = fail_cleanup

    def set_owner(self, owner):
        pass

    def initialize(self):
        self.trace.append(f"initialize {self.name}")
        if self.fail_init:
            raise RuntimeError("startup failure")

    def finalize(self):
        self.trace.append(f"finalize {self.name}")
        if self.fail_cleanup:
            raise RuntimeError("cleanup failure")


class StartupAgent(CleanThread):
    def setup(self):
        self.trace.append("setup")

    def execute(self):
        self.trace.append("execute")


def test_required_plugin_failure_prevents_readiness(tmp_path):
    trace = []
    bad = StartupPlugin(trace, "database", fail_init=True)
    bad.required = True
    path = tmp_path / "outcome"
    agent = StartupAgent(
        trace=trace,
        plugin=StartupAgent.Plugin(database=bad),
        outcome_writer=RecordingWriter(path),
    )
    agent.start()
    assert_outcome(agent, path, "failed", "database")
    assert not agent.state_events.ready_event.is_set()
    assert trace == ["initialize database", "finalize database"]


def test_optional_plugin_failure_does_not_prevent_readiness(tmp_path):
    trace = []
    bad = StartupPlugin(trace, "optional", fail_init=True, fail_cleanup=True)
    good = StartupPlugin(trace, "good")
    path = tmp_path / "outcome"
    agent = StartupAgent(
        trace=trace,
        plugin=StartupAgent.Plugin(optional=bad, good=good),
        outcome_writer=RecordingWriter(path),
    )
    messages = []
    sink = logger.add(messages.append, level="ERROR")
    try:
        agent.start()
        assert_outcome(agent, path, "succeeded")
    finally:
        logger.remove(sink)
    assert agent.state_events.ready_event.is_set()
    assert trace == [
        "initialize optional",
        "finalize optional",
        "initialize good",
        "setup",
        "execute",
        "finalize good",
    ]
    assert any("cleanup failure" in message for message in messages)


def test_required_plugin_failure_cleans_up_partial_startup(tmp_path):
    trace = []
    first = StartupPlugin(trace, "first", fail_cleanup=True)
    bad = StartupPlugin(trace, "database", fail_init=True)
    bad.required = True
    later = StartupPlugin(trace, "later")
    path = tmp_path / "outcome"
    agent = StartupAgent(
        trace=trace,
        plugin=StartupAgent.Plugin(first=first, database=bad, later=later),
        outcome_writer=RecordingWriter(path),
    )
    agent.start()
    assert_outcome(agent, path, "failed", "startup failure")
    assert trace == [
        "initialize first",
        "initialize database",
        "finalize first",
        "finalize database",
    ]


@pytest.mark.slow
def test_every_failure_of_a_process_is_told_once():
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("failed_agents_runner.py"))],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
    )
    text = re.sub(r"\x1b\[\d+m", "", result.stderr)
    assert result.stdout == "done\n", text

    told = re.findall(r"\| ERROR +\| (.+)$", text, re.M)
    killed = "failed: Process exited unexpectedly with exit code"
    assert sorted(told) == [
        f"Orchestrator | Agent 'exits' {killed} 7",
        f"Orchestrator | Agent 'killed' {killed} {KILLED}",
        "Orchestrator | Agent 'never-starts' startup acknowledgement timed out "
        "after 0.5s.",
        "exits-from-python | [exits-from-python] Lifecycle failed: SystemExit: 3",
        "raises | [raises] Lifecycle failed: ValueError: bad value",
    ]
    # The one that ignored its stop was killed too, and it was asked for.
    assert "Force-terminating process agent 'removed', which did not" in text
