import os
import threading
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec
from PyOrchestrate.core.attempt import OutcomeKind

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
    class Config(BaseProcessAgent.Config):
        exit_code = 0
        wait_for_stop = False

    config: Config

    def execute(self) -> None:
        if self.config.wait_for_stop:
            self.control_events.stop_event.wait()
        if self.config.exit_code:
            os._exit(self.config.exit_code)


class BlockingThreadWorker(BaseThreadAgent):
    """Wait for the test to release this worker, regardless of stop requests."""

    release_worker = threading.Event()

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


def deploy(engine, agent, name, config=None):
    engine.start()
    engine.apply(DeploymentSpec(name, AgentTemplate(agent, config), 1))
    entry = engine.memory.get_agent(name)
    wait_until(lambda: engine.workload(name).active == 1)
    return entry


def request_shutdown_when_alive(orchestrator, entry) -> threading.Thread:
    """Set the shutdown flag exactly like the CLI handler does, once running."""

    def run():
        deadline = time.monotonic() + 5
        while not entry.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        orchestrator.stop()

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_daemon_shutdown_terminates_cooperative_agent(orchestrator):
    entry = deploy(orchestrator, CooperativeWorker, "cooperative")
    requester = request_shutdown_when_alive(orchestrator, entry)

    orchestrator.join()
    requester.join(timeout=1)

    assert not entry.is_alive()
    assert entry.state is AgentLifecycleState.TERMINATED
    assert orchestrator.worker_pool.occupied_count == 0


def test_daemon_shutdown_force_terminates_stubborn_process_agent(orchestrator):
    orchestrator.config.agent_stop_timeout = 0.5
    entry = deploy(orchestrator, StubbornProcessWorker, "stubborn")
    requester = request_shutdown_when_alive(orchestrator, entry)

    orchestrator.join()
    requester.join(timeout=1)

    assert not entry.is_alive()
    assert entry.state is AgentLifecycleState.TERMINATED


def test_process_exit_releases_slot_and_reports_error(orchestrator):
    orchestrator.config.run_mode = RunMode.STOP_ON_EMPTY
    orchestrator.worker_pool.max_workers = 1

    terminated = []
    orchestrator.register_event(
        OrchestratorEvent.AGENT_TERMINATED,
        lambda agent_name: terminated.append(agent_name),
    )

    orchestrator.start()
    orchestrator.apply(
        JobSpec(
            "crashed",
            AgentTemplate(
                ExitingProcessWorker, ExitingProcessWorker.Config(exit_code=7)
            ),
        )
    )
    orchestrator.apply(JobSpec("queued", AgentTemplate(ExitingProcessWorker)))
    orchestrator.join()
    assert orchestrator.workload("crashed").result is OutcomeKind.FAILED
    assert orchestrator.workload("queued").result is OutcomeKind.SUCCEEDED
    assert orchestrator.worker_pool.occupied_count == 0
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


@pytest.mark.parametrize("exit_code", [0, 7])
def test_requested_process_stop_reports_termination_without_error(
    orchestrator, exit_code
):
    entry = deploy(
        orchestrator,
        ExitingProcessWorker,
        "stopped",
        ExitingProcessWorker.Config(exit_code=exit_code, wait_for_stop=True),
    )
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
    entry = deploy(orchestrator, CooperativeWorker, "stopped")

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
    release_worker = BlockingThreadWorker.release_worker
    release_worker.clear()
    entry = deploy(orchestrator, BlockingThreadWorker, "blocked")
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
    release_worker = BlockingThreadWorker.release_worker
    release_worker.clear()
    entry = deploy(orchestrator, BlockingThreadWorker, "blocked")
    try:
        assert orchestrator.shutdown(timeout=0.05) == ["blocked"]
        assert orchestrator.shutdown(timeout=0.05) == ["blocked"]
    finally:
        release_worker.set()
        entry.instance.join(timeout=3)
    assert orchestrator.shutdown() == []


def test_quarantined_thread_can_finish_after_shutdown(orchestrator):
    release_worker = BlockingThreadWorker.release_worker
    release_worker.clear()
    entry = deploy(orchestrator, BlockingThreadWorker, "blocked")
    try:
        assert orchestrator.shutdown(timeout=0.05) == ["blocked"]
    finally:
        release_worker.set()
        entry.instance.join(timeout=3)
    assert entry.instance.state_events.close_event.is_set()


def test_join_without_start_does_not_raise(orchestrator):
    """start_time is set at construction, so the closing log line has one."""
    orchestrator.stop()

    orchestrator.join()

    assert orchestrator._shutdown_completed


def test_shutdown_releases_the_orchestrator_resources(orchestrator):
    """The event executor and the queue feeder used to outlive every run."""
    orchestrator.register_event(
        OrchestratorEvent.AGENT_STARTED, lambda agent_name: None
    )
    before = {thread.name for thread in threading.enumerate()}
    entry = deploy(orchestrator, CooperativeWorker, "released")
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
    deploy(orchestrator, CooperativeWorker, "twice")

    assert orchestrator.shutdown() == []
    assert orchestrator.shutdown() == []


def test_cli_shutdown_command_terminates_agents(orchestrator):
    entry = deploy(orchestrator, CooperativeWorker, "cli-stopped")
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


def test_terminal_event_and_slot_release_are_once_per_key(orchestrator):
    from PyOrchestrate.core.attempt import AttemptOutcome, OutcomeKind
    from PyOrchestrate.core.orchestrator.runtime_monitor import TerminalAttempt

    release = BlockingThreadWorker.release_worker
    release.clear()
    entry = deploy(orchestrator, BlockingThreadWorker, "worker")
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
        assert orchestrator.worker_pool.occupied_count == 1
        assert not orchestrator.event_bus.get_history(
            agent_name="worker", event_type=OrchestratorEvent.AGENT_TERMINATED.value
        )
        release.set()
        wait_until(lambda: orchestrator.worker_pool.occupied_count == 0)
        orchestrator._controller.terminal(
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

    entry = deploy(orchestrator, ReplacementThread, "worker")
    old_key = entry.current_attempt_key
    try:
        release_first.set()
        wait_until(lambda: orchestrator.workload("worker").attempts_started == 2)
        entry = orchestrator.memory.get_agent("worker")
        wait_until(entry.is_alive)
        orchestrator._controller.terminal(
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
    release = BlockingThreadWorker.release_worker
    release.clear()
    entry = deploy(orchestrator, BlockingThreadWorker, "blocked")
    try:
        assert orchestrator.shutdown(timeout=0.05) == ["blocked"]
        assert orchestrator.worker_pool.occupied_count == 1
    finally:
        release.set()
        entry.instance.join(timeout=3)
    wait_until(lambda: orchestrator.worker_pool.occupied_count == 0)
    assert orchestrator.worker_pool.occupied_count == 0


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
    orchestrator.start()
    orchestrator.apply(JobSpec("constructor", AgentTemplate(SlowConstructor)))
    try:
        assert entered.wait(1)
        wait_until(
            lambda: "startup budget expired"
            in (orchestrator.workload("constructor").reason or "")
        )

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

    orchestrator.start()
    orchestrator.apply(DeploymentSpec("worker", AgentTemplate(FailsOnSecondStart), 1))
    wait_until(
        lambda: orchestrator.workload("worker").attempts_started == 2
        and orchestrator.worker_pool.occupied_count == 0
    )
    orchestrator.scale("worker", 0)
    history = orchestrator.event_bus.get_history(
        agent_name="worker", event_type=OrchestratorEvent.AGENT_TERMINATED.value
    )
    assert [record.data["outcome"] for record in history] == ["succeeded", "failed"]


def test_daemon_launcher_does_not_make_agent_daemon(orchestrator):
    release = BlockingThreadWorker.release_worker
    release.clear()
    entry = deploy(orchestrator, BlockingThreadWorker, "worker")
    try:
        assert entry.is_alive()
        assert not entry.instance.daemon
    finally:
        release.set()
