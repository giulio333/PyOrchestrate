"""The controller thread outlives the errors of the engine it drives."""

from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec
from PyOrchestrate.core.attempt import AttemptKey, AttemptOutcome, OutcomeKind
from PyOrchestrate.core.orchestrator.runtime_monitor import TerminalAttempt
from PyOrchestrate.core.orchestrator.worker_pool import WorkerPoolScheduler
from PyOrchestrate.core.workloads.controller import WorkloadController
from PyOrchestrate.core.workloads.spec import prepare_spec
from test.test_workload_lifecycle import Finite, wait_for


@dataclass
class Engine:
    """Stands in for the lifecycle manager, whose calls can be made to fail."""

    failures: int = 0
    live: list[AttemptKey] = field(default_factory=list)
    stopped: list[AttemptKey] = field(default_factory=list)
    terminated: list[AttemptKey] = field(default_factory=list)

    def launch(self, revision, name, key, workload) -> None:
        self.live.append(key)

    def _record(self, calls: list[AttemptKey], key: AttemptKey) -> None:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("no resources")
        calls.append(key)

    def stop(self, name, key) -> None:
        self._record(self.stopped, key)

    def terminate(self, name, key) -> None:
        self._record(self.terminated, key)


@pytest.fixture
def fake() -> Engine:
    return Engine()


@pytest.fixture
def controller(fake) -> Iterator[WorkloadController]:
    controller = WorkloadController(
        WorkerPoolScheduler(4),
        fake.launch,
        fake.stop,
        lambda name, terminal: None,
        fake.terminate,
        min_ready_time=0,
    )
    controller.start()
    yield controller
    fake.failures = 0
    controller.close()
    for key in fake.live:
        controller.terminal(TerminalAttempt(key, AttemptOutcome(OutcomeKind.CANCELLED)))
    assert controller.drained.wait(5)


def deploy(controller, name, replicas):
    spec = DeploymentSpec(name, AgentTemplate(Finite), replicas)
    return controller.apply(prepare_spec(spec))


def test_failed_stop_is_retried_and_leaves_other_workloads_alone(controller, fake):
    deploy(controller, "first", 1)
    deploy(controller, "second", 1)
    first = fake.live[0]
    fake.failures = 1

    assert controller.scale("first", 0).stopping == 0
    assert controller.scale("second", 2).starting == 2

    wait_for(lambda: fake.stopped == [first])
    assert controller.inspect("first").stopping == 1


def test_failed_termination_is_retried(controller, fake):
    deploy(controller, "app", 1)
    controller.scale("app", 0)
    fake.failures = 1

    controller.remove("app")

    wait_for(lambda: fake.terminated == fake.live)
