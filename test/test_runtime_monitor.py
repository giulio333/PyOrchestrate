"""Parent-side launch and terminal observation of real runtimes."""

import os
import threading
import time

import pytest

from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator


class ExitingProcess(BaseProcessAgent):
    def execute(self):
        if self.exit_code is not None:
            os._exit(self.exit_code)


class GatedThread(BaseThreadAgent):
    def __init__(self, *, construction_gate=None, launch_gate=None, **kwargs):
        super().__init__(**kwargs)
        self.construction_gate = construction_gate
        self.launch_gate = launch_gate
        self.executed = threading.Event()
        if construction_gate is not None:
            construction_gate.wait(5)

    def start(self):
        if self.launch_gate is not None:
            entered, release = self.launch_gate
            entered.set()
            release.wait(5)
        super().start()

    def execute(self):
        self.executed.set()


@pytest.fixture
def manager():
    orch = Orchestrator(config=Orchestrator.Config(enable_command_interface=False))
    yield orch.lifecycle_manager
    orch.shutdown()


def terminal_for(manager, entry):
    entry.instance.join(timeout=5)
    assert not entry.is_alive()
    (terminal,) = manager.monitor.scan()
    assert terminal.key == entry.current_attempt_key
    assert manager.monitor.scan() == ()
    return terminal.outcome


def test_spawn_outcome_written_before_exit_is_collected(manager):
    entry = manager.register_agent(ExitingProcess, "agent", exit_code=None)
    assert manager.start_agent("agent").started
    assert terminal_for(manager, entry).kind is OutcomeKind.SUCCEEDED


def test_clean_exit_without_record_is_unconfirmed(manager):
    entry = manager.register_agent(ExitingProcess, "agent", exit_code=0)
    assert manager.start_agent("agent").started
    assert terminal_for(manager, entry).kind is OutcomeKind.UNCONFIRMED


def test_nonzero_process_exit_reports_failure(manager):
    entry = manager.register_agent(ExitingProcess, "agent", exit_code=7)
    assert manager.start_agent("agent").started
    outcome = terminal_for(manager, entry)
    assert outcome.kind is OutcomeKind.FAILED
    assert "exit code 7" in outcome.reason


def test_fast_exit_during_launch_is_reported_once(manager):
    class FastExit(GatedThread):
        def start(self):
            super().start()
            self.join(timeout=3)
            assert manager.monitor.scan() == ()

    entry = manager.register_agent(FastExit, "agent")
    assert manager.start_agent("agent").started
    assert terminal_for(manager, entry).kind is OutcomeKind.SUCCEEDED


def test_stop_before_launch_commit_prevents_start(manager):
    entry = manager.register_agent(GatedThread, "agent")
    attempt = manager.prepare_start("agent")
    manager.request_stop(attempt.key)
    manager.execute_start("agent", attempt)
    assert not entry.is_initialized
    (terminal,) = manager.monitor.scan()
    assert terminal.key == attempt.key
    assert terminal.outcome.kind is OutcomeKind.CANCELLED


def test_stop_after_launch_commit_stops_late_start(manager):
    entered, release = threading.Event(), threading.Event()
    entry = manager.register_agent(GatedThread, "agent", launch_gate=(entered, release))
    attempt = manager.prepare_start("agent")
    launcher = threading.Thread(target=manager.execute_start, args=("agent", attempt))
    launcher.start()
    try:
        assert entered.wait(3)
        manager.request_stop(attempt.key)
        assert launcher.is_alive()
        assert manager.monitor.scan() == ()
    finally:
        release.set()
        launcher.join(5)
    assert terminal_for(manager, entry).kind is OutcomeKind.CANCELLED
    assert entry.control_events.stop_event.is_set()


def test_startup_timeout_releases_only_after_settlement(manager):
    release = threading.Event()
    entered = threading.Event()

    class SlowConstructor(GatedThread):
        def __init__(self, **kwargs):
            entered.set()
            super().__init__(construction_gate=release, **kwargs)

    manager.config.agent_start_timeout = 0.1
    entry = manager.register_agent(SlowConstructor, "agent")
    attempt = manager.prepare_start("agent")
    launcher = threading.Thread(target=manager.execute_start, args=("agent", attempt))
    launcher.start()
    try:
        assert entered.wait(3)
        deadline = time.monotonic() + 2
        while not attempt.runtime.expired and time.monotonic() < deadline:
            assert manager.monitor.scan() == ()
            time.sleep(0.01)
        assert attempt.runtime.expired
        assert launcher.is_alive()
    finally:
        release.set()
        launcher.join(5)
    assert not entry.instance.executed.is_set()
    (terminal,) = manager.monitor.scan()
    assert terminal.key == attempt.key
    assert terminal.outcome.kind is OutcomeKind.FAILED
    assert "timed out" in terminal.outcome.reason


class ExitsBeforeAcknowledgement(BaseProcessAgent):
    def _handle_start(self):
        os._exit(7)

    def execute(self):
        raise AssertionError("the process should have exited")


class FailsBeforeAcknowledgement(BaseThreadAgent):
    def _handle_start(self):
        raise ValueError("early failure")

    def execute(self):
        raise AssertionError("the thread should have exited")


@pytest.mark.parametrize(
    ("agent_type", "reason"),
    [
        (ExitsBeforeAcknowledgement, "exit code 7"),
        (FailsBeforeAcknowledgement, "early failure"),
    ],
)
def test_exit_before_acknowledgement_preserves_actual_failure(
    manager, agent_type, reason
):
    manager.config.agent_start_timeout = (
        20.0  # A busy computer starts a process slowly.
    )
    entry = manager.register_agent(agent_type, "agent")
    result = manager.start_agent("agent")
    assert not result.started
    outcome = terminal_for(manager, entry)
    assert outcome.kind is OutcomeKind.FAILED
    assert reason in outcome.reason


def test_cancelled_launch_signals_stop_even_if_stop_hook_raises(manager):
    entered, release = threading.Event(), threading.Event()

    class FailingStopThread(GatedThread):
        def execute(self):
            self.control_events.stop_event.wait(4)

        def on_stop(self):
            raise ValueError("broken stop hook")

    manager._FAILED_START_CLEANUP_TIMEOUT = 0.1
    entry = manager.register_agent(
        FailingStopThread, "agent", launch_gate=(entered, release)
    )
    attempt = manager.prepare_start("agent")
    launcher = threading.Thread(target=manager.execute_start, args=("agent", attempt))
    launcher.start()
    try:
        assert entered.wait(1)
        manager.request_stop(attempt.key)
        release.set()
        launcher.join(2)
        assert not launcher.is_alive()
        assert entry.instance.control_events.stop_event.is_set()
        assert terminal_for(manager, entry).kind is OutcomeKind.CANCELLED
    finally:
        release.set()
        launcher.join(2)
        if entry.is_initialized:
            entry.instance.control_events.stop_event.set()
            entry.instance.join(2)
