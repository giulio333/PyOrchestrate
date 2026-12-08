"""End-to-end tests for the orchestrator shutdown path.

The CLI 'shutdown' command only sets `_shutdown_requested`. These tests run real
agents to verify that leaving the join() loop actually terminates them before
channels and plugins are torn down.
"""

import os
import threading
import time

import pytest

from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    LoopingThreadAgent,
)
from PyOrchestrate.core.orchestrator.memory import AgentLifecycleState
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.command_handler import CommandHandler
from PyOrchestrate.core.utilities.event import AgentEvent, OrchestratorEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage


class CooperativeWorker(LoopingThreadAgent):
    """Loops forever until the cooperative stop event is set."""

    def cycle(self) -> None:
        time.sleep(0.01)


class StubbornProcessWorker(BaseProcessAgent):
    """Ignores the stop event, so only force-termination can end it."""

    def execute(self) -> None:
        while True:
            time.sleep(0.05)


class ExitingProcessWorker(BaseProcessAgent):
    def __init__(self, *, exit_code: int, wait_for_stop: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.exit_code = exit_code
        self.wait_for_stop = wait_for_stop

    def execute(self) -> None:
        if self.wait_for_stop:
            self.control_events.stop_event.wait()
        if self.exit_code:
            os._exit(self.exit_code)


class BlockingThreadWorker(BaseThreadAgent):
    """Wait for the test to release this worker, regardless of stop requests."""

    def __init__(self, *, release_worker: threading.Event, **kwargs):
        super().__init__(**kwargs)
        self.release_worker = release_worker

    def execute(self) -> None:
        self.release_worker.wait(timeout=10)


@pytest.fixture
def orchestrator():
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=False,
            check_interval=0.05,
            agent_stop_timeout=3.0,
        ),
        name="shutdown_orchestrator",
    )
    yield result
    result.worker_pool.shutdown_all(timeout=2.0)


def request_shutdown_when_alive(orchestrator, entry) -> threading.Thread:
    """Set the shutdown flag exactly like the CLI handler does, once running."""

    def run():
        deadline = time.monotonic() + 5
        while not entry.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        orchestrator._shutdown_requested = True

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_daemon_shutdown_terminates_cooperative_agent(orchestrator):
    entry = orchestrator.register_agent(CooperativeWorker, "cooperative")
    orchestrator.start()
    requester = request_shutdown_when_alive(orchestrator, entry)

    orchestrator.join()
    requester.join(timeout=1)

    assert not entry.is_alive()
    assert entry.state is AgentLifecycleState.TERMINATED
    assert orchestrator.worker_pool.all_finished


def test_daemon_shutdown_force_terminates_stubborn_process_agent(orchestrator):
    orchestrator.config.agent_stop_timeout = 0.5
    entry = orchestrator.register_agent(StubbornProcessWorker, "stubborn")
    orchestrator.start()
    requester = request_shutdown_when_alive(orchestrator, entry)

    orchestrator.join()
    requester.join(timeout=1)

    assert not entry.is_alive()
    assert entry.state is AgentLifecycleState.TERMINATED


def test_process_exit_releases_slot_and_reports_error(orchestrator):
    orchestrator.config.run_mode = RunMode.STOP_ON_EMPTY
    orchestrator.worker_pool.max_workers = 1
    entry = orchestrator.register_agent(ExitingProcessWorker, "crashed", exit_code=7)
    queued = orchestrator.register_agent(ExitingProcessWorker, "queued", exit_code=0)
    orchestrator.add_dependency("queued", ["crashed"])
    terminated = []
    orchestrator.register_event(
        OrchestratorEvent.AGENT_TERMINATED,
        lambda agent_name: terminated.append(agent_name),
    )

    orchestrator.start()
    orchestrator.join()

    assert entry.instance.exitcode == 7
    assert queued.instance.exitcode == 0
    assert orchestrator.worker_pool.all_finished
    errors = orchestrator.event_bus.get_history(
        agent_name="crashed", event_type=OrchestratorEvent.AGENT_ERROR.value
    )
    assert len(errors) == 1
    assert errors[0].severity == "ERROR"
    assert "exit code 7" in errors[0].data["error_message"]
    assert errors[0].data["exit_code"] == "7"
    assert sorted(terminated) == ["crashed", "queued"]
    assert not orchestrator.event_bus.get_history(
        agent_name="queued", event_type=OrchestratorEvent.AGENT_ERROR.value
    )


def test_late_close_does_not_duplicate_termination_after_reaping(orchestrator):
    entry = orchestrator.register_agent(ExitingProcessWorker, "worker", exit_code=7)
    for generation_id in (1, 2):
        assert orchestrator.worker_pool.start_agent("worker").started
        entry.instance.join(timeout=5)
        assert not entry.is_alive()
        orchestrator.reap_terminated_agents()
        orchestrator.message_router.route_agent_message(
            ServiceMessage.create_status(
                sender="worker",
                status="success",
                event_name=AgentEvent.AGENT_CLOSE.value,
                generation_id=generation_id,
            )
        )
        assert (
            len(
                orchestrator.event_bus.get_history(
                    agent_name="worker",
                    event_type=OrchestratorEvent.AGENT_TERMINATED.value,
                )
            )
            == generation_id
        )
    orchestrator.shutdown()


@pytest.mark.parametrize("exit_code", [0, 7])
def test_requested_process_stop_reports_termination_without_error(
    orchestrator, exit_code
):
    entry = orchestrator.register_agent(
        ExitingProcessWorker, "stopped", exit_code=exit_code, wait_for_stop=True
    )
    orchestrator.start()
    assert orchestrator.shutdown() == []

    assert entry.instance.exitcode == exit_code
    assert (
        len(
            orchestrator.event_bus.get_history(
                agent_name="stopped",
                event_type=OrchestratorEvent.AGENT_TERMINATED.value,
            )
        )
        == 1
    )
    assert not orchestrator.event_bus.get_history(
        agent_name="stopped", event_type=OrchestratorEvent.AGENT_ERROR.value
    )


def test_stop_ends_a_daemon_join(orchestrator):
    """RunMode.DAEMON documents stop() as a way out; it used to hang forever."""
    entry = orchestrator.register_agent(CooperativeWorker, "stopped")
    orchestrator.start()

    joined = threading.Thread(target=orchestrator.join)
    joined.start()
    time.sleep(0.2)
    orchestrator.stop()
    joined.join(timeout=10)

    assert not joined.is_alive()
    assert not entry.is_alive()
    assert entry.state is AgentLifecycleState.TERMINATED


def test_stop_ends_stop_on_empty_join_with_a_live_worker(orchestrator):
    orchestrator.config.run_mode = RunMode.STOP_ON_EMPTY
    orchestrator.config.agent_stop_timeout = 0.05
    release_worker = threading.Event()
    entry = orchestrator.register_agent(
        BlockingThreadWorker, "blocked", release_worker=release_worker
    )
    orchestrator.start()
    joined = threading.Thread(target=orchestrator.join)
    joined.start()
    try:
        orchestrator.stop()
        joined.join(timeout=3)

        assert not joined.is_alive()
        assert entry.state is AgentLifecycleState.QUARANTINED
        assert entry.is_alive()
    finally:
        release_worker.set()
        entry.instance.join(timeout=3)
        joined.join(timeout=3)


def test_repeated_shutdown_reports_live_workers(orchestrator):
    release_worker = threading.Event()
    entry = orchestrator.register_agent(
        BlockingThreadWorker, "blocked", release_worker=release_worker
    )
    orchestrator.start()
    try:
        assert orchestrator.shutdown(timeout=0.05) == ["blocked"]
        assert orchestrator.shutdown(timeout=0.05) == ["blocked"]
    finally:
        release_worker.set()
        entry.instance.join(timeout=3)
    assert orchestrator.shutdown() == []


def test_quarantined_thread_can_finish_after_shutdown(orchestrator):
    release_worker = threading.Event()
    entry = orchestrator.register_agent(
        BlockingThreadWorker, "blocked", release_worker=release_worker
    )
    orchestrator.start()
    try:
        assert orchestrator.shutdown(timeout=0.05) == ["blocked"]
    finally:
        release_worker.set()
        entry.instance.join(timeout=3)
    assert entry.instance.state_events.close_event.is_set()


def test_join_without_start_does_not_raise(orchestrator):
    """start_time is set at construction, so the closing log line has one."""
    orchestrator._shutdown_requested = True

    orchestrator.join()

    assert orchestrator._shutdown_completed


def test_shutdown_releases_the_orchestrator_resources(orchestrator):
    """The event executor and the queue feeder used to outlive every run."""
    orchestrator.register_event(
        OrchestratorEvent.AGENT_STARTED, lambda agent_name: None
    )
    before = {thread.name for thread in threading.enumerate()}
    entry = orchestrator.register_agent(CooperativeWorker, "released")
    orchestrator.start()
    orchestrator.stop()

    orchestrator.shutdown()

    assert not entry.is_alive()
    assert orchestrator.event_bus.event_manager._executor is None
    leaked = {
        thread.name
        for thread in threading.enumerate()
        if thread.is_alive() and thread.name not in before
    }
    assert not [name for name in leaked if "ThreadPoolExecutor" in name], leaked


def test_shutdown_is_idempotent(orchestrator):
    """PoolAgent.on_close() and join() can both reach it for one orchestrator."""
    orchestrator.register_agent(CooperativeWorker, "twice")
    orchestrator.start()

    assert orchestrator.shutdown() == []
    assert orchestrator.shutdown() == []


def test_cli_shutdown_command_terminates_agents(orchestrator):
    entry = orchestrator.register_agent(CooperativeWorker, "cli-stopped")
    handler = CommandHandler(orchestrator)
    orchestrator.start()

    deadline = time.monotonic() + 5
    while not entry.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)

    joined = threading.Thread(target=orchestrator.join)
    joined.start()
    handler.execute_command("shutdown", [])
    joined.join(timeout=10)

    assert not joined.is_alive()
    assert not entry.is_alive()
    assert entry.state is AgentLifecycleState.TERMINATED
