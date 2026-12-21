from concurrent.futures import Future
from contextlib import contextmanager
import multiprocessing
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Event

import pytest

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    ServiceSpec,
)
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.capabilities import CapabilityError, capability
from PyOrchestrate.core.utilities.event import AgentEvent, OrchestratorEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from test.test_workload_lifecycle import wait_for


@contextmanager
def running_engine():
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=4)
    )
    engine.start()
    try:
        yield engine
    finally:
        engine.shutdown()


@pytest.fixture
def engine():
    with running_engine() as orchestrator:
        yield orchestrator


def deploy(engine, name, agent, replicas=1):
    engine.apply(DeploymentSpec(name, AgentTemplate(agent), replicas))
    wait_for(lambda: engine.capability_broker.is_ready(name))


def test_service_lifecycle_and_admission(engine):
    commands = Queue()
    entered, release, heartbeat = Event(), Event(), Event()
    other_entered, other_release = Event(), Event()
    executions = []

    class Caller(BaseThreadAgent):
        def execute(self):
            super().execute()
            while not self.control_events.stop_event.is_set():
                try:
                    future, service, capability_name, args, options = commands.get(
                        timeout=0.05
                    )
                except Empty:
                    continue
                try:
                    future.set_result(
                        self.call_service(service, capability_name, args, **options)
                    )
                except Exception as error:
                    future.set_exception(error)

    class Reports(BaseThreadAgent):
        def execute(self):
            super().execute()
            self.control_events.stop_event.wait(15)

        @capability(description="Identify the replica")
        def identity(self, hold: bool = False) -> str:
            if hold:
                other_entered.set()
                assert other_release.wait(5)
            return str(self._attempt_key)

        @capability(description="Generate a report", side_effects=True, timeout=5)
        def generate(self, title: str) -> str:
            executions.append(title)
            self.send_message(
                ServiceMessage.create_status(
                    self.name, "success", AgentEvent.AGENT_HEARTBEAT.value
                )
            )
            entered.set()
            assert release.wait(5)
            return title

    def request(method="identity", *, service="reports", args=None, **options):
        future = Future()
        commands.put((future, service, method, args or {}, options))
        return future

    def assert_error(code, future):
        with pytest.raises(CapabilityError) as error:
            future.result(5)
        assert error.value.code == code

    engine.register_event(
        OrchestratorEvent.AGENT_HEARTBEAT, lambda **_: heartbeat.set()
    )
    deploy(engine, "consumer", Caller)
    assert_error(404, request())
    assert engine.apply_service(ServiceSpec("reports", "workers")).workload == "workers"
    assert_error(409, request())
    deploy(engine, "workers", Reports)
    first = request().result(5)
    assert_error(404, request("missing"))
    assert_error(403, request("generate", args={"title": "blocked"}))
    assert_error(400, request("generate", args={"title": 42}, allow_side_effects=True))

    engine.scale("workers", 0)
    wait_for(lambda: engine.memory.get_agent("workers") is None)
    assert_error(409, request())
    engine.scale("workers", 1)
    wait_for(lambda: engine.capability_broker.is_ready("workers"))
    replacement = request().result(5)
    assert replacement != first

    try:
        pending = request(
            "generate", args={"title": "once"}, timeout=1.5, allow_side_effects=True
        )
        assert entered.wait(5)
        assert heartbeat.wait(1), "router stopped processing events during the call"
        assert not pending.done()
        assert_error(504, pending)
        # Reply capacity is free while the selected replica is still executing.
        assert_error(429, request())
        engine.scale("workers", 2)
        wait_for(lambda: engine.workload("workers").ready == 2)
        next_call = request(args={"hold": True})
        assert other_entered.wait(5)
        release.set()
        wait_for(lambda: len(engine.capability_broker._executing) == 1)
        assert not next_call.done(), "late reply completed a different request"
        other_release.set()
        assert next_call.result(5) not in {first, replacement, "once"}
    finally:
        release.set()
        other_release.set()
    wait_for(lambda: not engine.capability_broker._executing)
    assert executions == ["once"]
    assert request().result(5) != "once"


class SpawnReports(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(15)

    @capability(description="Return the worker start method", timeout=5)
    def identify(self) -> str:
        return multiprocessing.get_start_method()

    @capability(description="Simulate an unexpected worker exit", timeout=5)
    def crash(self) -> str:
        os._exit(7)


class SpawnCaller(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        output: Path

    def execute(self):
        super().execute()
        assert multiprocessing.get_start_method() == "spawn"
        result = self.call_service("reports", "identify", {})
        try:
            self.call_service("reports", "crash", {})
        except CapabilityError as error:
            self.config.output.write_text(f"{result}:{error.code}")


def run_spawn_scenario(output):
    multiprocessing.set_start_method("spawn")
    with running_engine() as orchestrator:
        orchestrator.apply_service(ServiceSpec("reports", "workers"))
        deploy(orchestrator, "workers", SpawnReports)
        config = SpawnCaller.Config(output=output)
        orchestrator.apply(JobSpec("caller", AgentTemplate(SpawnCaller, config)))
        snapshot = wait_for(
            lambda: (
                item
                if (item := orchestrator.workload("caller")).result is not None
                else None
            )
        )
        assert snapshot.result is OutcomeKind.SUCCEEDED


def test_service_between_spawn_processes(tmp_path):
    output = tmp_path / "response"
    completed = subprocess.run(
        [sys.executable, "-m", "test.test_internal_service", str(output)],
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert output.read_text() == "spawn:502"


if __name__ == "__main__":
    from test.test_internal_service import run_spawn_scenario as run

    run(Path(sys.argv[1]))
