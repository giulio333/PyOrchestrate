import subprocess
import sys
from queue import Queue
from threading import Event

import pytest

from PyOrchestrate import AgentTemplate, ConfigMapRef, ConfigMapSpec, DeploymentSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from test.test_config_map_resolution import deployment
from test import test_workload_lifecycle
from test.test_workload_lifecycle import wait_for

pytestmark = pytest.mark.slow

engine = test_workload_lifecycle.engine


def revision_counts(snapshot):
    return [(item.revision, item.instances) for item in snapshot.instance_revisions]


def test_scale_changes_only_spec_version(engine):
    engine.apply_config_map(ConfigMapSpec("settings", {"selected": 4, "other": 1}))
    refs = {"limit": ConfigMapRef("settings", "selected")}
    initial = engine.apply(deployment(refs))
    assert (initial.spec_version, initial.template_revision) == (1, 1)
    for _ in range(2):
        scaled = engine.scale("app", 1)
        assert (scaled.spec_version, scaled.template_revision) == (2, 1)
    updated = engine.apply_config_map(
        ConfigMapSpec("settings", {"selected": 4, "other": 9})
    )
    assert updated.version == 2
    assert engine.workload("app").spec_version == 2
    equivalent = engine.apply(deployment(refs, target=1))
    assert (equivalent.spec_version, equivalent.template_revision) == (2, 1)
    engine.apply_config_map(ConfigMapSpec("alternative", {"picked": 4, "invalid": -1}))
    equivalent = engine.apply(
        deployment({"limit": ConfigMapRef("alternative", "picked")}, target=1)
    )
    assert (equivalent.spec_version, equivalent.template_revision) == (2, 1)
    with pytest.raises(ValueError, match="nonnegative"):
        engine.apply(
            deployment({"limit": ConfigMapRef("alternative", "invalid")}, target=2)
        )
    current = engine.workload("app")
    assert (
        current.desired_replicas,
        current.spec_version,
        current.template_revision,
    ) == (1, 2, 1)


def test_new_instances_use_current_revision_existing_instances_keep_their_own(engine):
    engine._controller._clock = lambda: 100.0
    started = Queue()
    release = [Event(), Event(), Event()]

    class Worker(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            value: int = 0

        def execute(self):
            super().execute()
            gate = next(gate for gate in release if not gate.is_set())
            started.put(self.config.value)
            gate.wait(5)

    template = AgentTemplate(
        Worker, config_refs={"value": ConfigMapRef("settings", "value")}
    )
    try:
        engine.apply_config_map(ConfigMapSpec("settings", {"value": 1}))
        engine.apply(DeploymentSpec("app", template, 2))
        assert started.get(timeout=5) == 1
        wait_for(lambda: engine.workload("app").active == 1)
        assert engine.workload("app").queued == 1
        engine.apply_config_map(ConfigMapSpec("settings", {"value": 2}))
        accepted = engine.apply(DeploymentSpec("app", template, 3))
        assert (accepted.spec_version, accepted.template_revision) == (2, 2)
        assert revision_counts(accepted) == [(1, 2), (2, 1)]
        release[0].set()
        assert started.get(timeout=5) == 1
        release[1].set()
        assert started.get(timeout=5) == 2
        scaled = engine.scale("app", 1)
        assert (scaled.spec_version, scaled.template_revision) == (3, 2)
        assert revision_counts(scaled) == [(2, 1)]
    finally:
        for gate in release:
            gate.set()


def run_spawn_scenario(scenario, tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "test.workload_spawn_runner", scenario, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_map_update_does_not_change_spawn_retry_inputs(tmp_path):
    run_spawn_scenario("job_retry", tmp_path)


def test_spawned_deployment_retry_keeps_old_revision_after_apply(tmp_path):
    run_spawn_scenario("deployment_retry", tmp_path)
