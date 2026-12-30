"""Changes to a running engine: rollouts, removals and capacity."""

from collections.abc import Iterator
from queue import Queue
from threading import Event, Thread
import time

import pytest

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    ServiceSpec,
)
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.capabilities import CapabilityError
from PyOrchestrate.core.utilities.validation import ConfigValidationError
from PyOrchestrate.core.workloads.config_map import prepared_maps
from PyOrchestrate.core.workloads.controller import WorkloadTypeError
from PyOrchestrate.core.workloads.spec import prepare_spec
from PyOrchestrate.core.workloads.state import RevisionCount
from test.test_workload_lifecycle import Failing, wait_for

pytestmark = pytest.mark.slow


class Server(BaseThreadAgent):
    """Serves until it is stopped, unless its settings are broken."""

    class Config(BaseThreadAgent.Config):
        value: int = 0
        broken: bool = False
        crash: bool = False

    config: Config

    def setup(self):
        super().setup()
        if self.config.broken:
            raise RuntimeError("cannot start")

    def execute(self):
        super().execute()
        if self.config.crash:
            self.control_events.stop_event.wait(0.1)
            raise RuntimeError("cannot run")
        self.control_events.stop_event.wait(30)


class HangingProcess(BaseProcessAgent):
    """Serves, or never gets past its setup and ignores the stop."""

    class Config(BaseProcessAgent.Config):
        hang: bool = False

    config: Config

    def setup(self):
        super().setup()
        while self.config.hang:
            time.sleep(1)

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)


@pytest.fixture
def engine() -> Iterator[Orchestrator]:
    orchestrator = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            max_workers=3,
            agent_stop_timeout=2,
            min_ready_time=0.3,
        )
    )
    orchestrator.start()
    try:
        yield orchestrator
    finally:
        assert orchestrator.shutdown() == []


def servers(replicas=3, name="app", **settings):
    template = AgentTemplate(Server, Server.Config(**settings))
    return DeploymentSpec(name, template, replicas)


def deploy(engine, spec):
    engine.apply(spec)
    wait_for(lambda: engine.workload(spec.name).ready == spec.replicas)


def rolled_out(engine, revision, replicas=3):
    status = engine.workload("app")
    return (
        status.ready == replicas
        and status.stopping == 0
        and status.instance_revisions == (RevisionCount(revision, replicas),)
    )


def test_apply_alone_keeps_running_replicas(engine):
    deploy(engine, servers())
    engine.apply(servers(value=1))
    time.sleep(0.5)
    status = engine.workload("app")
    assert status.template_revision == 2
    assert status.instance_revisions == (RevisionCount(1, 3),)


def test_rollout_replaces_replicas_one_at_a_time(engine):
    deploy(engine, servers())
    engine.apply(servers(value=1))
    status = engine.rollout("app")
    lowest = status.ready
    deadline = time.monotonic() + 15
    while not rolled_out(engine, 2) and time.monotonic() < deadline:
        lowest = min(lowest, engine.workload("app").ready)
        time.sleep(0.001)
    assert rolled_out(engine, 2)
    assert lowest == 2


def test_rollout_without_a_new_revision_changes_nothing(engine):
    deploy(engine, servers())
    engine.rollout("app")
    time.sleep(0.3)
    assert engine.workload("app").attempts_started == 3


def test_failed_revision_keeps_the_other_replicas(engine):
    deploy(engine, servers())
    engine.apply(servers(broken=True))
    engine.rollout("app")
    time.sleep(2)
    assert engine.workload("app").ready == 2
    engine.apply(servers())
    engine.rollout("app")
    wait_for(lambda: rolled_out(engine, 3))


def test_revision_that_crashes_after_its_setup_keeps_the_other_replicas(engine):
    deploy(engine, servers())
    engine.apply(servers(crash=True))
    engine.rollout("app")
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        old = {
            item.revision: item.instances
            for item in engine.workload("app").instance_revisions
        }
        assert old[1] >= 2
        time.sleep(0.005)
    assert engine.workload("app").attempts_started >= 5  # it kept crashing
    engine.apply(servers())
    engine.rollout("app")
    wait_for(lambda: rolled_out(engine, 3))


def test_available_counts_only_replicas_ready_for_long_enough(engine):
    engine.apply(servers(1, crash=True))
    wait_for(lambda: engine.workload("app").ready == 1)
    assert engine.workload("app").available == 0
    wait_for(lambda: engine.workload("app").ready == 0)
    engine.apply(servers(1))
    engine.rollout("app")
    wait_for(lambda: engine.workload("app").available == 1)


def hanging(replicas, hang):
    config = HangingProcess.Config(hang=hang)
    return DeploymentSpec("app", AgentTemplate(HangingProcess, config), replicas)


def test_rollout_terminates_a_process_that_does_not_stop(engine):
    engine.resize(2)
    deploy(engine, hanging(2, False))
    engine.apply(hanging(2, True))
    engine.rollout("app")
    wait_for(
        lambda: engine.workload("app").starting + engine.workload("app").active == 2
    )
    time.sleep(0.5)
    engine.apply(hanging(2, False))
    engine.rollout("app")
    wait_for(lambda: rolled_out(engine, 3, replicas=2))


@pytest.mark.parametrize("scale_first", [False, True])
def test_remove_terminates_a_process_that_does_not_stop(engine, scale_first):
    engine.apply(hanging(1, True))
    wait_for(lambda: engine.workload("app").active == 1)
    if scale_first:
        engine.scale("app", 0)
        wait_for(lambda: engine.workload("app").stopping == 1)
    engine.remove("app")
    wait_for(lambda: engine.workloads() == ())


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf")])
def test_min_ready_time_must_be_a_finite_duration(value):
    with pytest.raises(ConfigValidationError) as raised:
        Orchestrator.Config(min_ready_time=value)._validate()

    assert [item.field for item in raised.value.results] == ["min_ready_time"]


def test_rollout_continues_when_no_thread_can_be_started_to_stop(engine, monkeypatch):
    """The error ended the controller thread, and every later call hung."""
    deploy(engine, servers(value=1))
    start = Thread.start
    refused = []

    def refuse_stops(thread):
        if thread.name.startswith("Stop:"):
            refused.append(thread.name)
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(Thread, "start", refuse_stops)
    engine.apply(servers(value=2))
    engine.rollout("app")

    wait_for(lambda: rolled_out(engine, 2))
    assert len(refused) == 3


def test_second_rollout_supersedes_the_first(engine):
    deploy(engine, servers())
    for value in (1, 2):
        engine.apply(servers(value=value))
        engine.rollout("app")
    wait_for(lambda: rolled_out(engine, 3))
    assert {agent.instance.config.value for agent in engine.memory.agents} == {2}


def test_rollout_applies_to_existing_deployments_only(engine):
    with pytest.raises(KeyError):
        engine.rollout("missing")
    engine.apply(JobSpec("job", AgentTemplate(Server)))
    with pytest.raises(WorkloadTypeError):
        engine.rollout("job")


def test_removed_workload_stops_and_disappears(engine):
    deploy(engine, servers())
    engine.remove("app")
    wait_for(lambda: engine.workloads() == ())
    assert engine.memory.agents == []
    assert engine.worker_pool.occupied_count == 0


def test_removal_drops_queued_replicas_and_leaves_other_workloads(engine):
    deploy(engine, servers(name="other"))
    engine.apply(servers())
    engine.remove("app")
    assert [item.name for item in engine.workloads()] == ["other"]
    assert engine.workload("other").ready == 3


class Slow(Server):
    """Keeps running after a stop request, until it is released."""

    release = Event()

    def on_stop(self):
        super().on_stop()
        assert self.release.wait(10)


def test_name_is_reserved_while_a_workload_drains(engine):
    Slow.release.clear()
    spec = DeploymentSpec("app", AgentTemplate(Slow), 1)
    deploy(engine, spec)
    try:
        engine.remove("app")
        engine.remove("app")
        for change in (
            lambda: engine.apply(servers()),
            lambda: engine.scale("app", 2),
            lambda: engine.rollout("app"),
        ):
            with pytest.raises(ValueError, match="is being removed"):
                change()
        assert engine.workload("app").stopping == 1
    finally:
        Slow.release.set()
    wait_for(lambda: engine.workloads() == ())
    deploy(engine, servers())
    assert engine.workload("app").template_revision == 1


def test_removed_job_does_not_retry(engine):
    engine.apply(JobSpec("job", AgentTemplate(Failing), 5))
    wait_for(lambda: engine.workload("job").next_retry_delay is not None)
    engine.remove("job")
    assert engine.workloads() == ()


def test_removing_unknown_resources_raises_key_error(engine):
    for remove in (engine.remove, engine.remove_service, engine.remove_config_map):
        with pytest.raises(KeyError):
            remove("missing")


def test_removed_service_no_longer_routes_calls(engine):
    deploy(engine, servers(1))
    engine.apply_service(ServiceSpec("service", "app"))
    engine.remove_service("service")
    with pytest.raises(CapabilityError) as error:
        engine.capability_broker.invoke_service(
            "service", "any", {}, allow_side_effects=False, deadline=time.time() + 1
        )
    assert error.value.code == 404


def test_removed_config_map_leaves_running_replicas_alone(engine):
    engine.apply_config_map(ConfigMapSpec("settings", {"value": 7}))
    template = AgentTemplate(
        Server, config_refs={"value": ConfigMapRef("settings", "value")}
    )
    deploy(engine, DeploymentSpec("app", template, 1))
    prepared = prepare_spec(
        DeploymentSpec("late", template, 1),
        config_maps=prepared_maps(engine.resources().config_maps),
    )
    engine.remove_config_map("settings")
    with pytest.raises(KeyError):
        engine.config_map("settings")
    assert engine.workload("app").ready == 1
    # Removed between the validation of a workload and its admission.
    with pytest.raises(ValueError, match="changed during validation"):
        engine._controller.apply(prepared)


def test_resize_admits_queued_replicas(engine):
    engine.resize(1)
    engine.apply(servers())
    wait_for(lambda: engine.workload("app").ready == 1)
    assert engine.workload("app").queued == 2
    engine.resize(3)
    wait_for(lambda: engine.workload("app").ready == 3)
    assert engine.config.max_workers == 3


def test_shrinking_never_stops_running_agents(engine):
    gates = Queue()

    class Gated(BaseThreadAgent):
        def execute(self):
            super().execute()
            gate = Event()
            gates.put(gate)
            while not (gate.is_set() or self.control_events.stop_event.is_set()):
                gate.wait(0.01)

    deploy(engine, DeploymentSpec("app", AgentTemplate(Gated), 3))
    engine.resize(1)
    time.sleep(0.3)
    assert engine.workload("app").ready == 3
    gates.get(timeout=5).set()  # one replica ends by itself
    wait_for(lambda: engine.workload("app").queued == 1)
    time.sleep(0.6)  # past the 0.25 s before a restart
    assert engine.workload("app").active == 2
    assert engine.workload("app").attempts_started == 3


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_resize_rejects_invalid_capacity(engine, value):
    with pytest.raises(ValueError, match="max_workers"):
        engine.resize(value)
    assert engine.config.max_workers == 3
