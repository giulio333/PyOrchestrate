"""Changes to a running engine: rollouts, removals and capacity."""

from collections.abc import Iterator
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.workloads.controller import WorkloadTypeError
from PyOrchestrate.core.workloads.state import RevisionCount
from test.test_workload_lifecycle import wait_for


class Server(BaseThreadAgent):
    """Serves until it is stopped, unless its settings are broken."""

    class Config(BaseThreadAgent.Config):
        value: int = 0
        broken: bool = False

    config: Config

    def setup(self):
        super().setup()
        if self.config.broken:
            raise RuntimeError("cannot start")

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)


@pytest.fixture
def engine() -> Iterator[Orchestrator]:
    orchestrator = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=3)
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
