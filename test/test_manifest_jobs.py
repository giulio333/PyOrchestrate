"""The Jobs of a manifest, applied to a running orchestrator and read back."""

from collections.abc import Callable, Iterator
from copy import deepcopy
import json
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
)
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.workloads.spec import prepare_spec
from PyOrchestrate.manifest.runtime import ManifestConflict, runtime_of
from PyOrchestrate.manifest.yaml_loader import ManifestError
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec
from test.test_workload_lifecycle import wait_for

Y_TEXT = json.dumps(str(Path("/y")))
"""How `Path("/y")` is described: on Windows its slash is another."""


class Download(BaseThreadAgent):
    """It fails unless its URL is the right one."""

    class Config(BaseThreadAgent.Config):
        url: str = ""
        ratio: int | float = 1
        path: Path = Path("/x")

    config: Config

    def execute(self):
        super().execute()
        if not self.config.url.endswith("right"):
            raise RuntimeError("404")


class Waiting(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Read")
    def read(self) -> str:
        return ""


@pytest.fixture
def start() -> Iterator[Callable[..., Orchestrator]]:
    engines = []

    def start(**config) -> Orchestrator:
        settings = {
            "run_mode": RunMode.DAEMON,
            "enable_command_interface": False,
            "max_workers": 4,
            **config,
        }
        engine = Orchestrator(Orchestrator.Config(**settings))
        engines.append(engine)
        engine.start()
        return engine

    yield start
    for engine in engines:
        assert engine.shutdown() == []


def job(agent=Download, name="job", refs=None, plugin=None, **options) -> JobSpec:
    config = options.pop("config", None)
    settings = agent.Config(**config) if config else None
    return JobSpec(name, AgentTemplate(agent, settings, plugin, refs), **options)


def manage(engine: Orchestrator, spec: JobSpec) -> None:
    """Define a Job as a manifest does."""
    maps = {n: item.prepared for n, item in engine.resources().config_maps.items()}
    engine._accept(prepare_spec(spec, config_maps=maps), managed=True)


def document_of(engine: Orchestrator) -> dict[str, Any]:
    return deepcopy(runtime_of(engine).describe()["document"])


def apply(engine: Orchestrator, document: dict[str, Any], **options):
    return runtime_of(engine).apply(document, **options)


def rows(result) -> list[tuple[str, str, str, str]]:
    return [(c.kind, c.name, c.action, c.detail) for c in result.changes]


def ended(engine: Orchestrator, name="job"):
    wait_for(lambda: engine.workload(name).result is not None)
    return engine.workload(name)


def shared_url(engine: Orchestrator, url: Any) -> None:
    engine.apply_config_map(ConfigMapSpec("site", {"url": url}))


URL = {"url": ConfigMapRef("site", "url")}


def test_a_wrong_url_is_corrected_with_apply_and_the_job_run_again(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 1))
    manage(engine, job(config={"url": "wrong"}, max_attempts=1))
    assert ended(engine).result.value == "failed"
    document = document_of(engine)
    assert document["jobs"] == {
        "job": {
            "agent": "Download",
            "config": {"url": "wrong"},
            "maxAttempts": 1,
            "start": "auto",
        }
    }
    document["jobs"]["job"]["config"]["url"] = "right"

    changes = [("job", "job", "update", "config changed, used by the next run")]
    assert rows(apply(engine, document, dry_run=True)) == changes
    assert rows(apply(engine, document)) == changes

    corrected = engine.workload("job")
    assert (corrected.runs_started, corrected.result.value) == (1, "failed")
    assert corrected.edited_since_run is True
    engine.run_job("job")
    assert ended(engine).result.value == "succeeded"
    assert document_of(engine) == document
    assert rows(apply(engine, document)) == []


@pytest.mark.parametrize(
    "change, detail",
    [
        ({"config": {"ratio": 2, "url": "x"}}, "config changed"),
        # Equal in Python, but not the same setting.
        ({"config": {"ratio": 2.0}}, "config changed"),
        ({"config": {}}, "config changed"),
        ({"maxAttempts": 3}, "maxAttempts 1 -> 3"),
        ({"start": "auto"}, "start manual -> auto"),
        ({"agent": "Waiting", "config": {}}, "agent changed"),
        (
            {"config": {}, "maxAttempts": 2, "start": "auto"},
            "config changed, maxAttempts 1 -> 2, start manual -> auto",
        ),
    ],
)
def test_a_changed_job_says_what_changes_and_starts_nothing(start, change, detail):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    manage(engine, job(config={"ratio": 2}, start="manual"))
    document = document_of(engine)
    document["jobs"]["job"].update(change)
    before = engine.generation

    result = apply(engine, document)

    assert rows(result) == [("job", "job", "update", f"{detail}, used by the next run")]
    assert engine.generation == result.generation == before + 1
    assert engine.workload("job").runs_started == 0
    assert rows(apply(engine, document)) == []


def test_an_edit_of_the_limits_alone_is_no_edit_of_the_settings(start):
    # Built again from the document, the Config would lack what its constructor set.
    class Daily(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            day: str = ""

            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.day = kwargs.get("day", "26")

        def execute(self):
            super().execute()

    engine = start()
    manage(engine, job(Daily, config={"day": "26"}))
    ended(engine)
    document = document_of(engine)
    assert "config" not in document["jobs"]["job"]
    document["jobs"]["job"]["start"] = "manual"
    apply(engine, document)
    assert engine.workload("job").edited_since_run is False


def test_a_new_job_says_whether_it_starts(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(name="program"))  # A manifest may name the class of a code Job.
    document = document_of(engine)
    document["jobs"] = {
        "now": {"agent": "Download", "config": {"url": "right"}},
        "later": {"agent": "Download", "start": "manual"},
    }
    expected = [
        ("job", "now", "create", "starts now"),
        ("job", "later", "create", "waits to be run"),
    ]
    assert rows(apply(engine, document, dry_run=True)) == expected
    assert {item.name for item in engine.workloads()} == {"app", "program"}
    assert rows(apply(engine, document)) == expected
    assert ended(engine, "now").result.value == "succeeded"
    assert engine.workload("later").runs_started == 0


def test_jobs_come_after_what_they_call_and_leave_before_what_they_read(start):
    route = RouteSpec(service="app", capabilities=("read",), path="/app")
    engine = start(gateway=GatewayConfig(port=0, routes=(route,)))
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(name="program"))
    before = document_of(engine)
    document = {
        **before,
        "configMaps": {"site": {"url": "right"}},
        "jobs": {
            "job": {"agent": "Download", "configRefs": {"url": {"configMap": "site"}}}
        },
        "services": {"app": {"workload": "app"}},
        "gateway": {
            "port": 0,
            "routes": [{"path": "/app", "service": "app", "capabilities": ["read"]}],
        },
    }
    document["deployments"]["more"] = {"agent": "Waiting", "replicas": 0}
    result = apply(engine, document, prune=True)
    # The Route of the program was there, without the Service to express it.
    assert [change.kind for change in result.changes] == [
        "configMap",
        "service",
        "deployment",
        "job",
    ]
    assert ended(engine).result.value == "succeeded"
    del document["configMaps"], document["jobs"]
    result = apply(engine, document, prune=True)
    assert rows(result) == [
        ("job", "job", "delete", ""),
        ("configMap", "site", "delete", ""),
    ]


def test_removing_a_job_stops_its_open_run(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    manage(engine, job(Waiting))
    manage(engine, job(name="ended"))
    manage(engine, job(name="idle", start="manual"))
    ended(engine, "ended")
    wait_for(lambda: engine.workload("job").active == 1)
    document = document_of(engine)
    del document["jobs"]
    with pytest.raises(ManifestConflict, match="requires prune: job job, job ended"):
        apply(engine, document)
    assert rows(apply(engine, document, prune=True)) == [
        ("job", "job", "delete", "stops the current run"),
        ("job", "ended", "delete", ""),
        ("job", "idle", "delete", ""),
    ]
    wait_for(lambda: {item.name for item in engine.workloads()} == {"app"})


def test_a_config_map_change_is_not_a_change_of_its_jobs(start):
    engine = start()
    shared_url(engine, "wrong")
    manage(engine, job(refs=URL))
    assert ended(engine).result.value == "failed"
    document = document_of(engine)
    document["configMaps"]["site"]["url"] = "right"
    assert rows(apply(engine, document)) == [("configMap", "site", "update", "")]
    assert engine.workload("job").edited_since_run is False
    engine.run_job("job")
    assert ended(engine).result.value == "succeeded"


def test_a_broken_job_blocks_only_what_touches_it(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    shared_url(engine, "right")
    manage(engine, job(refs=URL, start="manual"))
    engine.remove_config_map("site")
    document = document_of(engine)
    refs = {"url": {"configMap": "site"}}
    assert document["jobs"]["job"]["configRefs"] == refs
    assert rows(apply(engine, document)) == []

    document["deployments"]["app"]["replicas"] = 1
    assert [row[1] for row in rows(apply(engine, document))] == ["app"]
    document["jobs"]["job"]["maxAttempts"] = 2
    with pytest.raises(ManifestError, match=r"^jobs\.job: .*'site'"):
        apply(engine, document)
    document["configMaps"] = {"site": {"url": "right"}}
    assert [row[1] for row in rows(apply(engine, document))] == ["site", "job"]


@pytest.mark.parametrize("maps", [{}, {"site": {"other": 1}}, {"site": {"url": 5}}])
def test_a_config_map_change_that_would_break_a_job_is_refused(start, maps):
    engine = start()
    shared_url(engine, "right")
    manage(engine, job(refs=URL, start="manual"))
    document = document_of(engine)
    document["configMaps"] = maps
    before = engine.resources()
    with pytest.raises(ManifestError, match=r"^jobs\.job: "):
        apply(engine, document, dry_run=True, prune=True)
    assert engine.resources() == before


def test_a_name_moves_between_the_sections_in_two_steps(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    manage(engine, job(start="manual"))
    before = engine.resources()

    document = document_of(engine)
    del document["deployments"]["app"]
    document["jobs"]["app"] = {"agent": "Waiting", "start": "manual"}
    message = "^job app: a Deployment has this name; remove it first, then add it$"
    with pytest.raises(ManifestConflict, match=message):
        apply(engine, document, prune=True)

    document = document_of(engine)
    del document["jobs"]["job"]
    document["deployments"]["job"] = {"agent": "Waiting", "replicas": 0}
    message = "^deployment job: a Job has this name; remove it first, then add it$"
    with pytest.raises(ManifestConflict, match=message):
        apply(engine, document, prune=True)
    assert engine.resources() == before


def test_the_name_of_a_job_still_stopping_is_refused(start):
    release = Event()

    class Slow(BaseThreadAgent):
        def execute(self):
            super().execute()
            release.wait(20)

    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    manage(engine, job(Slow))
    wait_for(lambda: engine.workload("job").active == 1)
    document = document_of(engine)
    engine.remove("job")
    try:
        with pytest.raises(ManifestConflict, match="job job was removed and is still"):
            apply(engine, document)
    finally:
        release.set()
    wait_for(lambda: len(engine.workloads()) == 1)
    assert rows(apply(engine, document)) == [("job", "job", "create", "starts now")]


def test_the_settings_of_a_job_made_in_code_are_kept(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    settings = {"path": Path("/y"), "url": "right"}
    manage(engine, job(config=settings, plugin=Download.Plugin()))
    ended(engine)
    described = runtime_of(engine).describe()
    assert described["code_only"] == [
        {"path": ["jobs", "job", "config", "path"], "text": Y_TEXT},
        {"path": ["jobs", "job", "plugin"], "text": None},
    ]
    document = document_of(engine)
    assert document["jobs"]["job"]["config"] == {"url": "right"}
    document["jobs"]["job"]["config"]["ratio"] = 5
    apply(engine, document)
    source = engine.resources().jobs["job"].source
    assert (source.template.config.path, source.template.config.ratio) == (
        Path("/y"),
        5,
    )
    assert source.template.plugin is not None

    document["jobs"]["job"] = {"agent": "Waiting"}
    message = "^job job: another agent would lose the settings made in code$"
    with pytest.raises(ManifestConflict, match=message):
        apply(engine, document)


@pytest.mark.parametrize("prune", [False, True])
def test_the_jobs_a_program_launches_are_left_alone(start, prune):
    engine = start(max_workers=20)
    engine.apply(DeploymentSpec("app", Waiting, 0))
    document = document_of(engine)
    generation = engine.generation
    for number in range(10):
        engine.apply(job(Waiting, name=f"work-{number}", config={}))
    assert engine.generation == generation
    described = runtime_of(engine).describe()
    assert described["document"] == document
    assert described["code_only"] == []

    document["deployments"]["app"]["replicas"] = 1
    result = apply(engine, document, prune=prune, expected_generation=generation)
    assert [row[1] for row in rows(result)] == ["app"]
    wait_for(lambda: all(item.active == 1 for item in engine.workloads()))
    assert len(engine.workloads()) == 11


def test_a_job_of_a_program_renames_no_class_of_the_document(start):
    engine = start()
    first, second = namesake("first"), namesake("second")
    engine.apply(DeploymentSpec("app", first, 0))
    document = document_of(engine)
    assert document["deployments"]["app"]["agent"] == "Same"
    engine.apply(job(second, start="manual"))
    assert document_of(engine) == document
    assert set(runtime_of(engine).describe()["agents"]) == {"Same", "second.Same"}
    assert rows(apply(engine, document)) == []


def test_the_replicas_may_take_every_slot_of_a_running_orchestrator(start):
    engine = start(max_workers=1)
    engine.apply(DeploymentSpec("app", Waiting, 1))
    document = document_of(engine)
    document["jobs"] = {"job": {"agent": "Waiting"}}
    assert rows(apply(engine, document)) == [("job", "job", "create", "starts now")]
    assert engine.workload("job").queued == 1


def test_the_last_job_can_go_only_when_a_deployment_stays(start):
    engine = start()
    manage(engine, job(start="manual"))
    document = document_of(engine)
    assert document["deployments"] == {}
    del document["deployments"]
    assert rows(apply(engine, document)) == []
    document["jobs"] = {}
    with pytest.raises(ManifestError, match="at least one Deployment or Job"):
        apply(engine, document, prune=True)


def named_as_it_is(engine: Orchestrator, **fields: Any) -> dict[str, Any]:
    """The document of what is running, with the code Job ``job`` added to it."""
    document = document_of(engine)
    document["jobs"] = {"job": {"agent": "Download", **fields}}
    return document


TAKEN = "managed by the manifest from now on"


def test_taking_over_an_ended_job_does_not_start_it(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(config={"url": "right"}))
    before = ended(engine)
    document = named_as_it_is(engine, config={"url": "right"})
    generation = engine.generation

    result = apply(engine, document)

    assert rows(result) == [("job", "job", "update", TAKEN)]
    assert result.generation == generation + 1
    # The same run of the same definition, not even edited.
    assert engine.workload("job") == before
    assert document_of(engine)["jobs"]["job"]["config"] == {"url": "right"}
    assert rows(apply(engine, document)) == []
    del document["jobs"]
    assert rows(apply(engine, document, prune=True)) == [("job", "job", "delete", "")]


def test_taking_over_with_changes_says_both(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(config={"url": "wrong", "path": Path("/y")}))
    ended(engine)
    document = named_as_it_is(engine, config={"url": "right"}, maxAttempts=2)

    result = apply(engine, document)

    detail = f"{TAKEN}, config changed, maxAttempts 1 -> 2, used by the next run"
    assert rows(result) == [("job", "job", "update", detail)]
    assert engine.workload("job").runs_started == 1
    assert runtime_of(engine).describe()["code_only"] == [
        {"path": ["jobs", "job", "config", "path"], "text": Y_TEXT}
    ]
    engine.run_job("job")
    assert ended(engine).result.value == "succeeded"


def test_a_broken_job_can_be_taken_over_as_it_is(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    shared_url(engine, "right")
    engine.apply(job(refs=URL, start="manual"))
    engine.remove_config_map("site")
    document = named_as_it_is(
        engine, configRefs={"url": {"configMap": "site"}}, start="manual"
    )
    assert rows(apply(engine, document)) == [("job", "job", "update", TAKEN)]


def test_a_job_taken_over_stays_managed_when_the_program_applies_it_again(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(start="manual"))
    apply(engine, named_as_it_is(engine, start="manual"))
    generation = engine.generation
    engine.apply(job(start="manual"))
    assert engine.generation == generation
    engine.apply(job(start="manual", max_attempts=4))
    assert engine.generation == generation + 1
    assert document_of(engine)["jobs"]["job"]["maxAttempts"] == 4


def edit_it(engine):
    engine.apply(job(start="manual", max_attempts=4))


def remove_it(engine):
    engine.remove("job")
    wait_for(lambda: not any(item.name == "job" for item in engine.workloads()))


def define_it_again(engine):
    remove_it(engine)
    engine.apply(job(start="manual"))


TOUCHED = "these Jobs were created, changed or removed meanwhile: job; try again"


@pytest.mark.parametrize("meanwhile", [edit_it, remove_it, define_it_again])
def test_a_job_the_program_touches_after_the_preview_is_refused(start, meanwhile):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(start="manual"))
    document = named_as_it_is(engine)
    preview = apply(engine, document, dry_run=True)
    meanwhile(engine)
    before = engine.resources()
    options = {
        "expected_generation": preview.generation,
        "expected_jobs": preview.jobs,
    }
    # The generation is still the one of the preview: only this tells.
    assert before.generation == preview.generation
    for dry_run in (True, False):
        with pytest.raises(ManifestConflict, match=f"^{TOUCHED}$"):
            apply(engine, document, dry_run=dry_run, **options)
    assert engine.resources() == before
    assert apply(engine, document, dry_run=True).jobs != preview.jobs


def test_a_job_the_program_creates_after_the_preview_is_refused(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(name="other", start="manual"))
    document = named_as_it_is(engine)
    preview = apply(engine, document, dry_run=True)
    assert rows(preview) == [("job", "job", "create", "starts now")]
    assert dict(preview.jobs) == {"job": None}
    engine.apply(job(start="manual"))
    with pytest.raises(ManifestConflict, match=f"^{TOUCHED}$"):
        apply(engine, document, expected_jobs=preview.jobs)
    assert engine.workload("job").runs_started == 0


def test_a_run_after_the_preview_does_not_make_it_old(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(start="manual"))
    document = named_as_it_is(engine, start="manual", maxAttempts=2)
    preview = apply(engine, document, dry_run=True)
    engine.run_job("job")
    ended(engine)
    result = apply(engine, document, expected_jobs=preview.jobs)
    assert result.changes == preview.changes


@pytest.mark.parametrize("meanwhile", [edit_it, define_it_again])
def test_a_job_touched_during_the_check_is_refused(start, monkeypatch, meanwhile):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    engine.apply(job(start="manual"))
    document = named_as_it_is(engine, maxAttempts=2)
    runtime = runtime_of(engine)
    plan = runtime._plan

    def plan_then_touch_the_job(*args):
        steps = plan(*args)
        meanwhile(engine)
        return steps

    monkeypatch.setattr(runtime, "_plan", plan_then_touch_the_job)
    with pytest.raises(ManifestConflict, match=f"^{TOUCHED}$"):
        runtime.apply(document)
    assert dict(engine.resources().jobs) == {}


def namesake(module: str) -> type[Waiting]:
    return type("Same", (Waiting,), {"__module__": module, "__qualname__": "Same"})


def test_the_file_of_a_takeover_can_be_applied_again_with_namesakes(start):
    engine = start()
    engine.apply(job(namesake("first"), name="one", start="manual"))
    engine.apply(job(namesake("second"), name="two", start="manual"))
    assert set(runtime_of(engine).describe()["agents"]) == {"first.Same", "second.Same"}
    document = document_of(engine)
    document["jobs"] = {"two": {"agent": "second.Same", "start": "manual"}}
    assert rows(apply(engine, document)) == [("job", "two", "update", TAKEN)]
    assert rows(apply(engine, document)) == []
    assert document_of(engine)["jobs"]["two"]["agent"] == "second.Same"


def test_a_takeover_renames_no_class_of_a_deployment(start):
    engine = start()
    engine.apply(DeploymentSpec("app", namesake("first"), 0))
    engine.apply(job(namesake("second"), start="manual"))
    document = document_of(engine)
    assert document["deployments"]["app"]["agent"] == "Same"
    document["jobs"] = {"job": {"agent": "second.Same", "start": "manual"}}
    apply(engine, document)
    assert document_of(engine)["deployments"] == document["deployments"]
    assert rows(apply(engine, document)) == []


def test_the_full_name_of_a_class_is_always_accepted(start):
    engine = start()
    engine.apply(DeploymentSpec("app", namesake("first"), 0))
    document = document_of(engine)
    document["deployments"]["app"]["agent"] = "first.Same"
    assert rows(apply(engine, document)) == []


TODAY = ["26"]


class Daily(BaseThreadAgent):
    """One of its defaults is the date."""

    class Config(BaseThreadAgent.Config):
        day: str = ""
        url: str = ""
        path: Path = Path("/x")

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.day = kwargs.get("day", TODAY[0])

    config: Config

    def execute(self):
        super().execute()


class Computed(BaseThreadAgent):
    """One of its settings is made from another."""

    class Config(BaseThreadAgent.Config):
        host: str = "a"
        address: str = ""

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.host = kwargs.get("host", "a")
            self.address = f"https://{self.host}"

    config: Config

    def execute(self):
        super().execute()


@pytest.fixture
def tomorrow() -> Iterator[Callable[[], None]]:
    TODAY[0] = "26"
    yield lambda: TODAY.__setitem__(0, "27")
    TODAY[0] = "26"


def daily(engine: Orchestrator, **fields: Any) -> dict[str, Any]:
    """A document with a Job of ``Daily``, as a person writes it."""
    document = document_of(engine)
    document["jobs"] = {"job": {"agent": "Daily", "start": "manual", **fields}}
    return document


@pytest.mark.parametrize("config", [{}, {"url": "x"}, {"day": "26"}, {"day": "27"}])
def test_a_file_changes_nothing_on_another_day(start, tomorrow, config):
    engine = start()
    engine.apply(job(Daily, name="program", start="manual"))
    document = daily(engine, config=config)
    apply(engine, document)
    tomorrow()
    assert rows(apply(engine, document)) == []
    # Editing the limits writes no setting that nobody chose.
    document["jobs"]["job"]["maxAttempts"] = 2
    apply(engine, document)
    assert document_of(engine)["jobs"]["job"].get("config", {}) == config
    assert rows(apply(engine, document)) == []


def test_a_job_with_code_settings_is_applied_back_on_another_day(start, tomorrow):
    engine = start()
    engine.apply(job(Daily, name="program", start="manual"))
    engine.apply(job(Daily, config={"path": Path("/y"), "url": "x"}, start="manual"))
    tomorrow()
    document = daily(engine, config={"url": "x"})
    assert rows(apply(engine, document)) == [("job", "job", "update", TAKEN)]
    assert rows(apply(engine, document_of(engine))) == []
    document["jobs"]["job"]["config"]["url"] = "z"
    assert len(apply(engine, document).changes) == 1
    assert rows(apply(engine, document)) == []
    assert document_of(engine)["jobs"]["job"]["config"] == {"url": "z"}
    assert runtime_of(engine).describe()["code_only"] == [
        {"path": ["jobs", "job", "config", "path"], "text": Y_TEXT}
    ]


def test_a_value_equal_to_the_default_of_today_is_kept(start, tomorrow):
    engine = start()
    engine.apply(job(Daily, name="program", start="manual"))
    manage(engine, job(Daily, config={"day": "26"}, start="manual"))
    document = daily(engine, config={"day": "26"})
    before = engine.generation
    assert len(apply(engine, document).changes) == 1
    assert engine.generation == before + 1
    assert rows(apply(engine, document)) == []
    tomorrow()
    assert document_of(engine)["jobs"]["job"]["config"] == {"day": "26"}
    assert engine.resources().jobs["job"].source.template.config.day == "26"


def test_the_values_of_a_config_that_computes_a_field_stay_in_the_document(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Computed, 0))
    document = document_of(engine)
    document["jobs"] = {"job": {"agent": "Computed", "config": {"host": "b"}}}
    apply(engine, document)
    assert document_of(engine)["jobs"]["job"]["config"] == {"host": "b"}
    assert rows(apply(engine, document)) == []


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_managed_job_removed_during_the_check_is_no_crash(
    start, monkeypatch, dry_run
):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    manage(engine, job(start="manual"))
    document = document_of(engine)
    del document["jobs"]
    runtime = runtime_of(engine)
    plan = runtime._plan

    def plan_without_the_job(*args):
        remove_it(engine)
        return plan(*args)

    monkeypatch.setattr(runtime, "_plan", plan_without_the_job)
    if dry_run:
        assert len(runtime.apply(document, prune=True, dry_run=True).changes) == 1
        return
    with pytest.raises(ManifestConflict, match="the resources changed while"):
        runtime.apply(document, prune=True)


def test_a_job_created_during_the_check_is_told_as_such(start, monkeypatch):
    engine = start()
    engine.apply(DeploymentSpec("app", Download, 0))
    document = named_as_it_is(engine)
    runtime = runtime_of(engine)
    plan = runtime._plan

    def plan_after_the_program(*args):
        engine.apply(job(start="manual"))
        return plan(*args)

    monkeypatch.setattr(runtime, "_plan", plan_after_the_program)
    with pytest.raises(ManifestConflict, match=f"^{TOUCHED}$"):
        runtime.apply(document)


def test_a_deployment_with_the_name_of_an_opaque_job_says_so(start):
    engine = start()
    engine.apply(job(Computed, config={"host": "b"}, start="manual"))
    assert engine.resources().jobs_in_code["job"].declaration.opaque
    document = document_of(engine)
    entry = {"agent": "Computed", "replicas": 0, "config": {"host": "c"}}
    document["deployments"]["job"] = entry
    with pytest.raises(ManifestConflict, match="a Job has this name"):
        apply(engine, document)


class Secret(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        token: str = "default-secret"
        url: str = ""

    config: Config

    def execute(self):
        super().execute()


def test_a_job_of_a_program_is_read_by_name(start):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    shared_url(engine, "right")
    engine.apply(
        job(
            config={"ratio": 2.0, "path": Path("/y")},
            refs=URL,
            plugin=Download.Plugin(),
            max_attempts=3,
            start="manual",
        )
    )
    engine.remove_config_map("site")
    before = runtime_of(engine).describe()

    described = runtime_of(engine).describe("job")

    read = described.pop("job")
    assert described == before
    assert "jobs" not in described["document"]
    document = {**document_of(engine), "jobs": {"job": read["entry"]}}
    version = apply(engine, document, dry_run=True).jobs["job"]
    assert read == {
        "name": "job",
        "version": version,
        "managed": False,
        "entry": {
            "agent": "Download",
            "config": {"ratio": 2.0},
            # The next run has no value for it: a person has to see it.
            "configRefs": {"url": {"configMap": "site"}},
            "maxAttempts": 3,
            "start": "manual",
        },
        "code_only": [
            {"path": ["jobs", "job", "config", "path"], "text": Y_TEXT},
            {"path": ["jobs", "job", "plugin"], "text": None},
        ],
    }


def test_a_job_of_the_manifest_is_read_by_name_too(start):
    engine = start()
    manage(engine, job(config={"url": "x"}, start="manual"))
    described = runtime_of(engine).describe("job")
    assert described["job"]["managed"] is True
    assert described["job"]["entry"] == described["document"]["jobs"]["job"]


def test_reading_a_job_tells_no_default(start):
    engine = start()
    engine.apply(job(Secret, config={"url": "x"}, start="manual"))
    read = runtime_of(engine).describe("job")["job"]
    assert read["entry"]["config"] == {"url": "x"}
    assert "default-secret" not in repr(read)


@pytest.mark.parametrize("name", ["none", "app"])
def test_only_a_job_is_read_by_name(start, name):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    with pytest.raises(KeyError):
        runtime_of(engine).describe(name)


@pytest.mark.parametrize(
    "spec",
    [
        {"config": {"url": "x", "ratio": 2.0, "path": Path("/y")}},
        {"plugin": Download.Plugin(), "max_attempts": 4},
        {"agent": Computed, "config": {"host": "b"}},
        {"refs": URL},
    ],
)
def test_the_entry_of_a_job_can_be_applied_as_it_is(start, spec):
    engine = start()
    engine.apply(DeploymentSpec("app", Waiting, 0))
    shared_url(engine, "right")
    engine.apply(job(**spec, start="manual"))
    document = document_of(engine)
    document["jobs"] = {"job": runtime_of(engine).describe("job")["job"]["entry"]}
    assert rows(apply(engine, document)) == [("job", "job", "update", TAKEN)]
    assert rows(apply(engine, document)) == []
