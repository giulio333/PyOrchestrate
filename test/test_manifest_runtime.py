"""Differences between manifests, applied to a real orchestrator."""

from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from threading import Event, Thread
from typing import Any

import pytest

from PyOrchestrate import Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.utilities.validation import check
from PyOrchestrate.core.workloads.state import RevisionCount
from PyOrchestrate.manifest import commands
from PyOrchestrate.manifest.compiler import compile_manifest
from PyOrchestrate.manifest.runtime import (
    ApplyResult,
    Change,
    ManifestApplyError,
    ManifestConflict,
    ManifestRuntime,
    runtime_of,
)
from PyOrchestrate.manifest.yaml_loader import ManifestError
from test.test_workload_lifecycle import wait_for

SENTINEL = "sentinel-value"


class Server(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        label: str = "default"
        broken: bool = False

        @check("label", "could not check label")
        def check_label(self) -> bool:
            if self.label == SENTINEL:
                raise ValueError(f"cannot use {self.label}")
            if self.label == "blocking":
                validating.set()
                assert release.wait(10)
            return True

    config: Config

    def setup(self):
        super().setup()
        if self.config.broken:
            raise RuntimeError("cannot start")

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)

    def on_stop(self):
        super().on_stop()
        assert release.wait(10)

    @capability(description="The configured label")
    def label(self) -> str:
        return self.config.label

    @capability(description="Answer")
    def ping(self) -> str:
        return "pong"


class OtherServer(Server):
    pass


validating, release = Event(), Event()
AGENTS = {"Server": Server, "OtherServer": OtherServer}
DOCUMENT: dict[str, Any] = {
    "version": 1,
    "orchestrator": {"maxWorkers": 4},
    "configMaps": {"shared": {"label": "one", "unused": 1}, "spare": {"key": 1}},
    "deployments": {
        "workers": {
            "agent": "Server",
            "replicas": 1,
            "configRefs": {"label": {"configMap": "shared"}},
        },
        "standalone": {"agent": "Server", "replicas": 1, "config": {"label": "own"}},
    },
    "services": {
        "workers": {"workload": "workers"},
        "standalone": {"workload": "standalone"},
    },
    "gateway": {
        "port": 0,
        "routes": [
            {"path": "/workers", "service": "workers", "capabilities": ["label"]},
            {"path": "/own", "service": "standalone", "capabilities": ["label"]},
        ],
    },
}


@pytest.fixture
def document() -> dict[str, Any]:
    return deepcopy(DOCUMENT)


def admit(orchestrator, manifest):
    for service in manifest.services:
        orchestrator.apply_service(service)
    orchestrator.start()
    for config_map in manifest.config_maps:
        orchestrator.apply_config_map(config_map)
    for deployment in manifest.deployments:
        orchestrator.apply(deployment)


@pytest.fixture
def runtime() -> Iterator[ManifestRuntime]:
    release.set()
    validating.clear()
    manifest = compile_manifest(DOCUMENT, AGENTS)
    orchestrator = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=False,
            min_ready_time=0.2,
            max_workers=manifest.max_workers,
            gateway=manifest.gateway,
        )
    )
    try:
        with orchestrator._changing():
            admit(orchestrator, manifest)
        wait_for(lambda: all(item.ready == 1 for item in orchestrator.workloads()))
        yield ManifestRuntime(orchestrator, manifest, AGENTS)
    finally:
        release.set()
        assert orchestrator.shutdown() == []


def state(runtime):
    """Everything an apply may change."""
    engine = runtime.orchestrator
    return (
        runtime.generation,
        engine.config.max_workers,
        engine.config.gateway.routes,
        {n: m.prepared for n, m in engine._controller.config_maps.items()},
        dict(engine.capability_broker._services),
        {
            item.name: (
                item.desired_replicas,
                item.template_revision,
                item.spec_version,
            )
            for item in engine.workloads()
        },
    )


def attempts(runtime, name):
    return runtime.orchestrator.workload(name).attempts_started


def converged(runtime, name, revision, replicas=1):
    status = runtime.orchestrator.workload(name)
    return (
        status.ready == replicas
        and status.stopping == 0
        and status.instance_revisions == (RevisionCount(revision, replicas),)
    )


def labels(runtime, name):
    return {
        agent.instance.config.label
        for agent in runtime.orchestrator.memory.agents
        if agent.workload_name == name
    }


def test_same_document_changes_nothing(runtime, document):
    before = state(runtime)
    document["gateway"]["routes"].reverse()
    assert runtime.apply(deepcopy(DOCUMENT)) == ApplyResult(1, (), False)
    assert runtime.apply(document) == ApplyResult(1, (), False)
    assert state(runtime) == before


def test_a_value_in_place_of_a_reference_is_recorded(runtime, document):
    workers = document["deployments"]["workers"]
    del workers["configRefs"]
    workers["config"] = {"label": "one"}
    result = runtime.apply(document)
    assert result.changes == (
        Change("deployment", "workers", "update", "config source changed"),
    )
    assert result.generation == 2
    assert runtime.orchestrator.workload("workers").template_revision == 1
    assert runtime.describe()["document"]["deployments"]["workers"] == workers
    assert runtime.apply(document).changes == ()


def test_describe_follows_a_manual_scale(runtime, document):
    assert runtime.describe()["document"] == document
    runtime.orchestrator.scale("workers", 3)
    described = runtime.describe()
    assert described["generation"] == 2
    assert described["document"]["deployments"]["workers"]["replicas"] == 3
    with pytest.raises(ManifestConflict, match="generation is 2, not 1"):
        runtime.apply(document, expected_generation=1)


def test_a_change_during_the_check_is_a_conflict(runtime, document):
    document["configMaps"]["spare"]["key"] = 2
    document["deployments"]["standalone"]["config"]["label"] = "blocking"
    failures = []

    def apply():
        try:
            runtime.apply(document)
        except ManifestConflict as error:
            failures.append(str(error))

    release.clear()
    thread = Thread(target=apply)
    thread.start()
    try:
        assert validating.wait(5)
        runtime.orchestrator.scale("workers", 2)
    finally:
        release.set()
        thread.join(10)
    assert len(failures) == 1
    assert "changed while the manifest was being checked" in failures[0]
    now = runtime.describe()
    assert now["generation"] == 2
    assert now["document"]["configMaps"]["spare"] == {"key": 1}
    assert now["document"]["deployments"]["standalone"]["config"] == {"label": "own"}


def edited(document):
    """One change of each kind."""
    document["orchestrator"]["maxWorkers"] = 6
    document["configMaps"]["shared"]["label"] = "two"
    document["configMaps"]["added"] = {"key": 1}
    document["deployments"]["standalone"].update(agent="OtherServer", replicas=2)
    document["deployments"]["extra"] = {"agent": "Server", "replicas": 1}
    document["services"]["standalone"]["workload"] = "extra"
    document["services"]["extra"] = {"workload": "extra"}
    routes = document["gateway"]["routes"]
    routes[1]["capabilities"] = ["label", "ping"]
    routes.append({"path": "/extra", "service": "extra", "capabilities": ["ping"]})
    return document


EDITS = (
    Change("orchestrator", "maxWorkers", "update", "4 -> 6"),
    Change("configMap", "shared", "update"),
    Change("configMap", "added", "create"),
    Change("deployment", "workers", "rollout", "config changed"),
    Change("deployment", "standalone", "rollout", "agent changed, replicas 1 -> 2"),
    Change("deployment", "extra", "create", "replicas 1"),
    Change("service", "standalone", "update", "workload standalone -> extra"),
    Change("service", "extra", "create"),
    Change("route", "/own", "update", "capabilities changed"),
    Change("route", "/extra", "create"),
)


def test_reports_and_applies_each_kind_of_change(runtime, document):
    assert runtime.apply(edited(document)) == ApplyResult(2, EDITS, False)
    engine = runtime.orchestrator
    wait_for(lambda: converged(runtime, "workers", 2))
    wait_for(lambda: converged(runtime, "standalone", 2, replicas=2))
    wait_for(lambda: converged(runtime, "extra", 1))
    assert labels(runtime, "workers") == {"two"}
    assert engine.config.max_workers == engine.worker_pool.max_workers == 6
    assert engine.capability_broker._services["standalone"].workload == "extra"
    assert {route.path for route in engine.config.gateway.routes} == {
        *("/workers", "/own", "/extra")
    }
    assert runtime.apply(document).changes == ()


def test_dry_run_has_no_effect(runtime, document):
    before = state(runtime)
    assert runtime.apply(edited(document), dry_run=True) == ApplyResult(1, EDITS, True)
    assert state(runtime) == before


def test_config_map_change_rolls_only_dependent_deployments(runtime, document):
    document["configMaps"]["shared"]["unused"] = 2
    result = runtime.apply(document)
    assert result.changes == (Change("configMap", "shared", "update"),)
    document["configMaps"]["shared"]["label"] = "two"
    result = runtime.apply(document)
    assert [(item.name, item.action) for item in result.changes] == [
        ("shared", "update"),
        ("workers", "rollout"),
    ]
    wait_for(lambda: converged(runtime, "workers", 2))
    assert attempts(runtime, "standalone") == 1


def test_removal_requires_prune(runtime, document):
    del document["configMaps"]["spare"]
    del document["deployments"]["standalone"]
    del document["services"]["standalone"]
    del document["gateway"]["routes"][1]
    document["configMaps"]["shared"]["label"] = "two"
    before = state(runtime)
    for dry_run in (False, True):
        with pytest.raises(ManifestConflict, match="prune") as error:
            runtime.apply(document, dry_run=dry_run)
        for resource in (
            *("configMap spare", "deployment standalone"),
            *("service standalone", "route /own"),
        ):
            assert resource in str(error.value)
    assert state(runtime) == before

    result = runtime.apply(document, prune=True)
    assert [(item.kind, item.name) for item in result.changes[-4:]] == [
        ("route", "/own"),
        ("service", "standalone"),
        ("deployment", "standalone"),
        ("configMap", "spare"),
    ]
    assert {item.action for item in result.changes[-4:]} == {"delete"}
    engine = runtime.orchestrator
    wait_for(lambda: [item.name for item in engine.workloads()] == ["workers"])
    assert set(engine._controller.config_maps) == {"shared"}
    assert set(engine.capability_broker._services) == {"workers"}
    assert [route.path for route in engine.config.gateway.routes] == ["/workers"]


def test_a_name_still_stopping_is_refused_before_any_effect(runtime, document):
    del document["deployments"]["standalone"]
    del document["services"]["standalone"]
    del document["gateway"]["routes"][1]
    release.clear()
    runtime.apply(document, prune=True)
    restored = deepcopy(DOCUMENT)
    restored["configMaps"]["shared"]["label"] = "two"
    before = state(runtime)
    with pytest.raises(ManifestConflict, match="standalone.*still stopping"):
        runtime.apply(restored)
    assert state(runtime) == before
    release.set()
    wait_for(lambda: len(runtime.orchestrator.workloads()) == 1)
    runtime.apply(restored)
    wait_for(lambda: converged(runtime, "standalone", 1))
    wait_for(lambda: converged(runtime, "workers", 2))
    assert len(runtime.orchestrator.memory.agents) == 2


def test_restart_only_fields_reject_the_whole_document(runtime, document):
    before = state(runtime)
    document["gateway"]["port"] = 8123
    document["orchestrator"]["commands"] = {"allow": "development"}
    document["configMaps"]["shared"]["label"] = "two"
    with pytest.raises(ManifestConflict, match="restart") as error:
        runtime.apply(document)
    assert "gateway.port, orchestrator.commands" in str(error.value)
    del document["gateway"], document["orchestrator"]["commands"]
    with pytest.raises(ManifestConflict, match="restart: gateway$"):
        runtime.apply(document, prune=True)
    assert state(runtime) == before


def test_gateway_cannot_be_added_while_running(document):
    without = {key: value for key, value in document.items() if key != "gateway"}
    manifest = compile_manifest(without, AGENTS)
    orchestrator = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            max_workers=manifest.max_workers,
            run_mode=RunMode.DAEMON,
        )
    )
    try:
        admit(orchestrator, manifest)
        runtime = ManifestRuntime(orchestrator, manifest, AGENTS)
        with pytest.raises(ManifestConflict, match="restart: gateway$"):
            runtime.apply(document)
    finally:
        orchestrator.shutdown()


def test_apply_overrides_a_manual_scale(runtime, document):
    runtime.orchestrator.scale("workers", 3)
    wait_for(lambda: runtime.orchestrator.workload("workers").ready == 3)
    result = runtime.apply(document)
    assert result.changes == (
        Change("deployment", "workers", "update", "replicas 3 -> 1"),
    )
    wait_for(lambda: converged(runtime, "workers", 1))


def test_a_deployment_is_validated_only_while_compiling(runtime, document, monkeypatch):
    validated: list[str] = []
    validate = Server.Config._validate

    def counted(config):
        validated.append(config.label)
        return validate(config)

    monkeypatch.setattr(Server.Config, "_validate", counted)
    document["deployments"]["standalone"]["config"]["label"] = "two"
    _, live = runtime._read()
    validated.clear()
    compile_manifest(document, live.agents, running=live)
    compiled = sorted(validated)
    assert {"one", "two"} <= set(compiled)
    # Each request checks its own document, as if it was the first one.
    for _ in range(2):
        validated.clear()
        changes = runtime.apply(document, dry_run=True).changes
        assert changes == (
            Change("deployment", "standalone", "rollout", "config changed"),
        )
        assert sorted(validated) == compiled


@pytest.mark.parametrize("dry_run", [True, False])
def test_invalid_document_leaves_everything_unchanged(runtime, document, dry_run):
    before = state(runtime)
    document["configMaps"]["shared"]["label"] = SENTINEL
    with pytest.raises(ManifestError, match="deployments.workers") as error:
        runtime.apply(document, dry_run=dry_run)
    assert SENTINEL not in str(error.value)
    assert state(runtime) == before


def test_previous_document_restores_a_failed_rollout(runtime, document):
    previous = deepcopy(document)
    previous["deployments"]["workers"]["replicas"] = 2
    runtime.apply(previous)
    wait_for(lambda: converged(runtime, "workers", 1, replicas=2))
    document["deployments"]["workers"].update(replicas=2, config={"broken": True})
    runtime.apply(document)
    engine = runtime.orchestrator
    wait_for(lambda: engine.workload("workers").next_retry_delay is not None)
    assert engine.workload("workers").ready == 1
    runtime.apply(previous)
    wait_for(lambda: converged(runtime, "workers", 3, replicas=2))


def test_expected_generation_and_concurrent_apply_conflict(runtime, document):
    with pytest.raises(ManifestConflict, match="generation is 1, not 2"):
        runtime.apply(document, expected_generation=2)
    assert runtime.apply(document, expected_generation=1).generation == 1

    blocked = deepcopy(document)
    blocked["deployments"]["standalone"]["config"]["label"] = "blocking"
    release.clear()
    first = Thread(target=runtime.apply, args=(blocked,))
    first.start()
    try:
        assert validating.wait(5)
        with pytest.raises(ManifestConflict, match="in progress"):
            runtime.apply(document)
    finally:
        release.set()
        first.join(10)
    assert runtime.generation == 2


def test_a_manifest_checked_on_another_instance_is_refused(runtime, document):
    """The generation alone repeats: every orchestrator counts from the start."""
    document["orchestrator"]["maxWorkers"] = 5
    before = state(runtime)
    for dry_run in (True, False):
        with pytest.raises(ManifestConflict, match="was started again"):
            runtime.apply(
                document,
                dry_run=dry_run,
                expected_generation=1,
                expected_instance="another",
            )
    assert state(runtime) == before
    instance = runtime.describe()["instance"]
    result = runtime.apply(document, expected_generation=1, expected_instance=instance)
    assert result.generation == 2


def test_replicas_and_max_workers_grow_and_shrink_together(runtime, document):
    document["orchestrator"]["maxWorkers"] = 6
    document["deployments"]["workers"]["replicas"] = 5
    runtime.apply(document)
    wait_for(lambda: converged(runtime, "workers", 1, replicas=5))
    document["orchestrator"]["maxWorkers"] = 2
    document["deployments"]["workers"]["replicas"] = 1
    document["configMaps"]["shared"]["label"] = "two"
    result = runtime.apply(document)
    assert result.changes[-1] == Change(
        "orchestrator", "maxWorkers", "update", "6 -> 2"
    )
    wait_for(lambda: converged(runtime, "workers", 2))
    assert runtime.orchestrator.worker_pool.occupied_count == 2


def test_partial_failure_says_what_was_applied(runtime, document, monkeypatch):
    def refuse(spec):
        raise ValueError(f"cannot apply {SENTINEL}")

    document["configMaps"]["shared"]["label"] = "two"
    with monkeypatch.context() as patch:
        patch.setattr(runtime.orchestrator, "_accept", refuse)
        with pytest.raises(ManifestApplyError) as error:
            runtime.apply(document)
    assert error.value.applied == (Change("configMap", "shared", "update"),)
    assert "deployment workers" in str(error.value)
    assert "configMap shared" in str(error.value)
    assert SENTINEL not in str(error.value)
    assert runtime.generation == 2
    # The previous file undoes the part that was applied.
    result = runtime.apply(deepcopy(DOCUMENT))
    assert result.changes == (Change("configMap", "shared", "update"),)
    result = runtime.apply(document)
    assert [item.action for item in result.changes] == ["update", "rollout"]


def test_apply_after_the_shutdown_is_refused(runtime, document):
    document["configMaps"]["shared"]["label"] = "two"
    runtime.orchestrator.shutdown()
    with pytest.raises(ManifestApplyError, match="shutting down") as error:
        runtime.apply(document)
    assert error.value.applied == ()
    assert runtime.generation == 1


def test_the_generation_returned_is_the_one_of_the_apply(runtime, document):
    """A change right after the apply must not pass for part of it."""
    engine = runtime.orchestrator
    changing = engine._changing
    others = []

    @contextmanager
    def changing_then_scaled():
        with changing():
            yield
        if not others and not engine._changes_open:
            others.append(Thread(target=engine.scale, args=("workers", 3)))
            others[0].start()
            others[0].join(0.3)

    document["configMaps"]["spare"]["key"] = 2
    engine._changing = changing_then_scaled
    try:
        assert runtime.apply(document).generation == 2
    finally:
        del engine._changing
        others[0].join(10)
    assert engine.generation == 3


def test_clients_are_answered_while_a_manifest_starts(document):
    release.clear()
    validating.clear()
    orchestrator = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=False,
            gateway=None,
        )
    )
    del document["gateway"]
    document["orchestrator"] = {}
    release.set()
    manifest = compile_manifest(document, AGENTS)
    release.clear()
    slow = manifest.deployments[1].template.config
    slow.label = "blocking"
    thread = Thread(
        target=commands._admit, args=(orchestrator, manifest, AGENTS, lambda: False)
    )
    thread.start()
    try:
        assert validating.wait(5)
        reading = Thread(
            target=lambda: runtime_of(orchestrator).describe(), daemon=True
        )
        reading.start()
        reading.join(2)
        assert not reading.is_alive()
        with pytest.raises(ManifestConflict, match="has not started"):
            runtime_of(orchestrator).apply(document)
    finally:
        release.set()
        thread.join(10)
        assert orchestrator.generation == 1
        assert orchestrator.shutdown() == []
