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
    result.shutdown(timeout=2.0)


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
        wait_until(lambda: not orchestrator.worker_pool.tracks_agent("worker"))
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


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert predicate()


def test_queue_progresses_without_join(orchestrator):
    started = []

    class First(BaseThreadAgent):
        def execute(self):
            started.append("first")
            assert self.release.wait(3)

    class Second(BaseThreadAgent):
        def execute(self):
            started.append("second")

    release = threading.Event()
    orchestrator.worker_pool.max_workers = 1
    orchestrator.register_agent(First, "first", release=release)
    orchestrator.register_agent(Second, "second")
    orchestrator.add_dependency("second", ["first"])
    orchestrator.start()
    try:
        assert orchestrator.worker_pool.is_queued("second")
        release.set()
        wait_until(lambda: orchestrator.worker_pool.all_finished, timeout=2)
        assert started == ["first", "second"]
    finally:
        release.set()
        orchestrator.shutdown()


def test_terminal_event_and_slot_release_are_once_per_key(orchestrator):
    from PyOrchestrate.core.attempt import AttemptOutcome, OutcomeKind
    from PyOrchestrate.core.orchestrator.runtime_monitor import TerminalAttempt

    release = threading.Event()
    entry = orchestrator.register_agent(
        BlockingThreadWorker, "worker", release_worker=release
    )
    orchestrator.start()
    try:
        entry.instance._handle_stop()
        close_message = ServiceMessage.create_status(
            sender="worker",
            status="success",
            event_name=AgentEvent.AGENT_CLOSE.value,
            generation_id=entry.generation_id,
        )
        close_message.payload["attempt_key"] = entry.current_attempt_key
        orchestrator.message_router.route_agent_message(close_message)
        assert orchestrator.worker_pool.tracks_agent("worker")
        assert not orchestrator.event_bus.get_history(
            agent_name="worker", event_type=OrchestratorEvent.AGENT_TERMINATED.value
        )
        release.set()
        wait_until(lambda: orchestrator.worker_pool.all_finished)
        orchestrator._consume_terminal(
            TerminalAttempt(
                entry.current_attempt_key, AttemptOutcome(OutcomeKind.SUCCEEDED)
            )
        )
        records = orchestrator.event_bus.get_history(
            agent_name="worker", event_type=OrchestratorEvent.AGENT_TERMINATED.value
        )
        assert len(records) == 1
        assert records[0].data["outcome"] == "succeeded"
    finally:
        release.set()
        orchestrator.shutdown()


def test_late_event_cannot_release_replacement_slot(orchestrator):
    from PyOrchestrate.core.attempt import AttemptOutcome, OutcomeKind
    from PyOrchestrate.core.orchestrator.runtime_monitor import TerminalAttempt

    release_first = threading.Event()
    release_next = threading.Event()

    class ReplacementThread(BaseThreadAgent):
        def execute(self):
            gate = release_first if self.generation_id == 1 else release_next
            assert gate.wait(5)

    entry = orchestrator.register_agent(ReplacementThread, "worker")
    orchestrator.start()
    old_key = entry.current_attempt_key
    try:
        release_first.set()
        wait_until(lambda: orchestrator.worker_pool.all_finished)
        assert orchestrator.worker_pool.start_agent("worker").started
        orchestrator._consume_terminal(
            TerminalAttempt(old_key, AttemptOutcome(OutcomeKind.SUCCEEDED))
        )
        assert entry.current_attempt_key != old_key
        assert entry.is_alive()
        assert orchestrator.worker_pool.occupied_count == 1
    finally:
        release_first.set()
        release_next.set()
        orchestrator.shutdown()


def test_blocking_thread_retains_slot_until_exit_after_shutdown(orchestrator):
    release = threading.Event()
    entry = orchestrator.register_agent(
        BlockingThreadWorker, "blocked", release_worker=release
    )
    orchestrator.start()
    try:
        assert orchestrator.shutdown(timeout=0.05) == ["blocked"]
        assert orchestrator.worker_pool.occupied_count == 1
    finally:
        release.set()
        entry.instance.join(timeout=3)
    wait_until(lambda: orchestrator.worker_pool.occupied_count == 0)
    assert orchestrator.worker_pool.all_finished


def test_blocked_constructor_is_reported_and_cannot_launch_after_shutdown(orchestrator):
    entered, release, executed = (threading.Event() for _ in range(3))

    class SlowConstructor(BaseThreadAgent):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            entered.set()
            assert release.wait(5)

        def execute(self):
            executed.set()

    orchestrator.config.agent_start_timeout = 0.1
    orchestrator.worker_pool.max_workers = 1
    orchestrator.register_agent(SlowConstructor, "constructor")
    orchestrator.start()
    try:
        assert entered.wait(1)
        assert orchestrator.worker_pool.occupied_count == 1
        assert orchestrator.shutdown(timeout=0.05) == ["constructor"]
        assert orchestrator.worker_pool.occupied_count == 1
    finally:
        release.set()
    wait_until(lambda: orchestrator.worker_pool.occupied_count == 0)
    assert not executed.is_set()


def test_failed_launch_after_restart_keeps_terminal_history(orchestrator):
    class FailsOnSecondStart(BaseThreadAgent):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            if self.generation_id == 2:
                raise RuntimeError("failed to construct replacement")

        def execute(self):
            pass

    orchestrator.register_agent(FailsOnSecondStart, "worker")
    orchestrator.start()
    wait_until(lambda: orchestrator.worker_pool.all_finished)
    orchestrator.worker_pool.start_agent("worker")
    wait_until(lambda: orchestrator.worker_pool.all_finished)
    history = orchestrator.event_bus.get_history(
        agent_name="worker", event_type=OrchestratorEvent.AGENT_TERMINATED.value
    )
    assert [record.data["outcome"] for record in history] == ["succeeded", "failed"]


def test_old_stop_hook_cannot_stop_replacement(orchestrator):
    first_stop_entered, release_hook, first_exit, second_exit = (
        threading.Event() for _ in range(4)
    )

    class Worker(BaseThreadAgent):
        def execute(self):
            gate = first_exit if self.generation_id == 1 else second_exit
            gate.wait(5)

        def on_stop(self):
            if self.generation_id == 1:
                first_stop_entered.set()
                release_hook.wait(5)

    entry = orchestrator.register_agent(Worker, "worker")
    orchestrator.start()
    first = entry.instance
    try:
        orchestrator.worker_pool.stop_agent("worker")
        assert first_stop_entered.wait(2)
        first_exit.set()
        wait_until(lambda: orchestrator.worker_pool.all_finished)
        assert orchestrator.worker_pool.start_agent("worker").started
        second = entry.instance
        assert first._attempt_key is not None
        orchestrator.lifecycle_manager.request_stop(first._attempt_key)
        release_hook.set()
        assert first.control_events.stop_event.wait(2)
        assert not second.control_events.stop_event.is_set()
    finally:
        release_hook.set()
        first_exit.set()
        second_exit.set()


def test_daemon_launcher_does_not_make_agent_daemon(orchestrator):
    release = threading.Event()
    entry = orchestrator.register_agent(
        BlockingThreadWorker, "worker", release_worker=release
    )
    orchestrator.start()
    try:
        assert entry.is_alive()
        assert not entry.instance.daemon
    finally:
        release.set()
