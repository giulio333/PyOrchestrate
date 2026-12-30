"""The manifest endpoints of the web interface, over a real orchestrator."""

from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import zipfile

from fastapi.testclient import TestClient
import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.manifest.compiler import compile_manifest
from PyOrchestrate.manifest.runtime import ManifestRuntime
from PyOrchestrate.manifest.strict_yaml import format_mapping, parse_mapping
from PyOrchestrate.web_interface import manifest_api
from PyOrchestrate.web_interface.server import WebServerConfig, create_app
from test.test_manifest_runtime import AGENTS, DOCUMENT, Server, admit, release
from test.test_workload_lifecycle import wait_for

ROOT = Path(__file__).parent.parent
SENTINEL = "sentinel-value"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def web(address, **config) -> TestClient:
    return TestClient(create_app(WebServerConfig(socket_path=address, **config)))


@contextmanager
def started(source: str = "manifest", label: str = "own") -> Iterator[Orchestrator]:
    """An orchestrator at generation 1, admitted by a manifest or by a program."""
    release.set()
    document = deepcopy(DOCUMENT)
    document["configMaps"]["shared"]["ratio"] = 10.0
    document["deployments"]["standalone"]["config"]["label"] = label
    manifest = compile_manifest(document, AGENTS)
    orchestrator = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{free_port()}",
            max_workers=manifest.max_workers,
            gateway=manifest.gateway,
        )
    )
    try:
        if source == "manifest":
            orchestrator.manifest_runtime = ManifestRuntime(
                orchestrator, manifest, AGENTS
            )
        with orchestrator._changing():
            admit(orchestrator, manifest)
        wait_for(lambda: all(item.ready == 1 for item in orchestrator.workloads()))
        yield orchestrator
    finally:
        release.set()
        assert orchestrator.shutdown() == []


@pytest.fixture(params=["manifest", "code"])
def engine(request):
    """The same resources, admitted by a manifest or by a program."""
    with started(request.param) as orchestrator:
        yield orchestrator


@pytest.fixture
def client(engine):
    with web(engine.config.command_zmq_address, allow_control=True) as client:
        yield client


def read(client):
    response = client.get("/api/manifest")
    assert response.status_code == 200, response.text
    return response.json()


def post(client, action, text, expected=None, **body):
    if expected is not None:
        body["expected_generation"] = expected
    return client.post(f"/api/manifest/{action}", json={"yaml": text, **body})


def set_replicas(value):
    path = ["deployments", "workers", "replicas"]
    return {"op": "set", "path": path, "text": str(value)}


def drafted(client, text, *edits):
    response = post(client, "draft", text, edits=list(edits))
    assert response.status_code == 200, response.text
    return response.json()["yaml"]


def changed(text, change):
    document = parse_mapping(text)
    change(document)
    return format_mapping(document)


def test_get_describes_the_running_orchestrator(engine, client):
    state = read(client)
    assert state["instance"] == engine.instance_id
    assert (state["generation"], state["can_apply"]) == (1, True)
    document = parse_mapping(state["yaml"])
    assert document["deployments"] == DOCUMENT["deployments"]
    assert type(document["configMaps"]["shared"]["ratio"]) is float
    assert state["view"]["configMaps"]["shared"]["ratio"] == {"text": "10.0"}
    assert state["agents"]["Server"]["config"]["label"] == "string"
    assert {item["name"] for item in state["workloads"]} == {"workers", "standalone"}
    assert isinstance(state["code_only"], list)


def test_form_edit_previews_only_that_change(client):
    text = drafted(client, read(client)["yaml"], set_replicas(2))
    response = post(client, "preview", text, 1)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "generation": 1,
        "dry_run": True,
        "changes": [
            {
                "kind": "deployment",
                "name": "workers",
                "action": "update",
                "detail": "replicas 1 -> 2",
            }
        ],
        "jobs": {},
    }
    assert read(client)["generation"] == 1


def test_apply_changes_the_running_orchestrator(engine, client):
    text = drafted(client, read(client)["yaml"], set_replicas(2))
    response = post(client, "apply", text, 1, prune=False)
    assert (response.status_code, response.json()["generation"]) == (200, 2)
    assert engine.workload("workers").desired_replicas == 2
    state = read(client)
    assert state["generation"] == 2
    assert parse_mapping(state["yaml"]) == parse_mapping(text)


def test_get_follows_a_scale(engine, client):
    engine.scale("workers", 3)
    state = read(client)
    assert state["generation"] == 2
    assert state["view"]["deployments"]["workers"]["replicas"] == 3


def test_preview_shows_removals_and_apply_needs_the_confirmation(client):
    def remove(document):
        del document["configMaps"]["spare"]

    text = changed(read(client)["yaml"], remove)
    changes = post(client, "preview", text, 1).json()["changes"]
    assert [(item["name"], item["action"]) for item in changes] == [("spare", "delete")]
    refused = post(client, "apply", text, 1, prune=False)
    assert refused.status_code == 409
    assert "configMap spare" in refused.json()["detail"]
    assert post(client, "apply", text, 1, prune=True).status_code == 200


def test_a_change_in_between_is_a_conflict(engine, client):
    text = drafted(client, read(client)["yaml"], set_replicas(2))
    engine.scale("workers", 3)
    response = post(client, "apply", text, 1, prune=False)
    assert response.status_code == 409
    assert "the generation is 2, not 1" in response.json()["detail"]
    assert engine.workload("workers").desired_replicas == 3


def test_a_job_the_program_changes_in_between_is_a_conflict(engine, client):
    engine.apply(JobSpec("job", Server, start="manual"))

    def name_the_job(document):
        document["jobs"] = {"job": {"agent": "Server", "start": "manual"}}

    seen = read(client)
    assert "jobs" not in seen["view"]
    text = changed(seen["yaml"], name_the_job)
    versions = post(client, "preview", text, 1).json()["jobs"]
    engine.apply(JobSpec("job", Server, max_attempts=2, start="manual"))
    assert read(client)["generation"] == 1
    for action, options in (("preview", {}), ("apply", {"prune": False})):
        response = post(client, action, text, 1, expected_jobs=versions, **options)
        assert response.status_code == 409, response.text
        assert response.json()["detail"].startswith("these Jobs were created, changed")
    versions = post(client, "preview", text, 1).json()["jobs"]
    response = post(client, "apply", text, 1, expected_jobs=versions, prune=False)
    assert (response.status_code, response.json()["generation"]) == (200, 2)
    assert read(client)["view"]["jobs"]["job"]["maxAttempts"] == 1


def test_a_job_is_read_by_name(engine, client):
    class Export(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            ratio: float = 1.0

        def execute(self):
            super().execute()

    name = "a/b c?d"
    template = AgentTemplate(Export, Export.Config(ratio=10.0))
    engine.apply(JobSpec(name, template, start="manual"))
    plain = read(client)
    assert "job" not in plain and "jobs" not in plain["view"]
    response = client.get("/api/manifest", params={"job": name})
    assert response.status_code == 200, response.text
    state = response.json()
    read_job = state.pop("job")
    assert state == plain
    assert (read_job["name"], read_job["managed"]) == (name, False)
    assert read_job["view"] == {
        "agent": "Export",
        "config": {"ratio": {"text": "10.0"}},
        "maxAttempts": 1,
        "start": "manual",
    }
    assert "entry" not in read_job
    for missing in ("none", "workers", ""):
        response = client.get("/api/manifest", params={"job": missing})
        assert response.status_code == 404, response.text


def test_a_preview_of_another_instance_is_not_applied():
    """As after a restart: the same generation, with other settings."""
    with started() as engine, started(label="edited") as restarted:
        with web(engine.config.command_zmq_address, allow_control=True) as client:
            seen = read(client)
            text = drafted(client, seen["yaml"], set_replicas(2))
            instance = {"expected_instance": seen["instance"]}
            assert post(client, "preview", text, 1, **instance).status_code == 200
        with web(restarted.config.command_zmq_address, allow_control=True) as client:
            now = read(client)
            assert now["generation"] == seen["generation"] == 1
            for response in (
                post(client, "preview", text, 1, **instance),
                post(client, "apply", text, 1, prune=True, **instance),
            ):
                assert response.status_code == 409, response.text
                assert "was started again" in response.json()["detail"]
            assert read(client)["yaml"] == now["yaml"]


def test_draft_without_edits_keeps_the_text(client):
    text = "# why\nversion: 1\ndeployments:   {}  # none\n"
    assert drafted(client, text) == text
    assert "#" not in drafted(client, text, set_replicas(1))


@pytest.mark.parametrize("action", ["draft", "preview", "apply"])
def test_invalid_yaml_reports_the_position(client, action):
    body = {"draft": {}, "preview": {"expected": 1}, "apply": {"expected": 1}}
    prune = {"prune": True} if action == "apply" else {}
    text = f"version: 1\nkey: &{SENTINEL} 1\n"
    response = post(client, action, text, **body[action], **prune)
    assert response.status_code == 400
    assert response.json()["detail"].startswith("line 2, column 6: ")
    assert SENTINEL not in response.text


def test_the_text_is_limited(client):
    response = post(client, "draft", "a: " + "è" * 131073)
    assert response.status_code == 400
    assert "262144 bytes" in response.json()["detail"]


def test_an_edit_that_does_not_fit_is_refused(client):
    edit = {"op": "remove", "path": ["deployments", SENTINEL]}
    response = post(client, "draft", "version: 1\ndeployments: {}\n", edits=[edit])
    assert response.status_code == 400
    assert "edits[0]" in response.json()["detail"]


def test_reading_works_without_control(engine):
    with web(engine.config.command_zmq_address) as client:
        state = read(client)
        assert state["can_apply"] is False
        text = drafted(client, state["yaml"], set_replicas(2))
        assert post(client, "preview", text, 1).status_code == 403
        assert post(client, "apply", text, 1, prune=True).status_code == 403
    assert engine.generation == 1


def test_api_needs_the_token():
    config = {"enable_auth": True, "auth_token": "right", "allow_control": True}
    with web(f"tcp://127.0.0.1:{free_port()}", **config) as client:
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            answers = [client.get("/api/manifest", headers=headers)]
            for action in ("draft", "preview", "apply"):
                answers.append(
                    client.post(f"/api/manifest/{action}", json={}, headers=headers)
                )
            assert {item.status_code for item in answers} <= {401, 403}
        right = {"Authorization": "Bearer right"}
        body = {"yaml": "a: 1"}
        answer = client.post("/api/manifest/draft", json=body, headers=right)
        assert answer.status_code == 200


def test_cross_site_form_posts_are_refused(engine, client):
    body = '{"yaml": "version: 1", "expected_generation": 1, "prune": true}'
    response = client.post(
        "/api/manifest/apply", content=body, headers={"Content-Type": "text/plain"}
    )
    assert response.status_code == 422
    assert engine.generation == 1


def test_an_orchestrator_that_does_not_answer(monkeypatch):
    monkeypatch.setattr(manifest_api, "CHECK_TIMEOUT", 0.2)
    with web(f"tcp://127.0.0.1:{free_port()}", allow_control=True) as client:
        assert client.get("/api/manifest").status_code == 503
        # Nothing was sent, so the outcome is known.
        response = post(client, "apply", "version: 1\n", 1, prune=True)
        assert response.status_code == 503


def test_unknown_outcome_is_not_reported_as_a_failure(engine, monkeypatch):
    """The orchestrator receives the manifest, and its answer comes too late."""
    release.clear()
    monkeypatch.setattr(manifest_api, "APPLY_TIMEOUT", 0.3)

    def block(document):
        document["deployments"]["standalone"]["config"]["label"] = "blocking"

    with web(engine.config.command_zmq_address, allow_control=True) as client:
        text = changed(read(client)["yaml"], block)
        try:
            response = post(client, "apply", text, 1, prune=True)
        finally:
            release.set()
        assert response.status_code == 504
        assert "may have been applied" in response.json()["detail"]
        wait_for(lambda: engine.generation == 2)


def test_missing_yaml_support_says_what_to_install(monkeypatch):
    for name in list(sys.modules):
        if name in (
            "PyOrchestrate.manifest.editing",
            "PyOrchestrate.manifest.strict_yaml",
        ):
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "yaml", None)
    with web(f"tcp://127.0.0.1:{free_port()}", allow_control=True) as client:
        for response in (
            client.get("/api/manifest"),
            post(client, "draft", "a: 1"),
            post(client, "preview", "a: 1", 1),
            post(client, "apply", "a: 1", 1, prune=True),
        ):
            assert response.status_code == 501
            assert (
                'pip install "PyOrchestrate[web,manifest] @ '
                'git+https://github.com/giulio333/PyOrchestrate.git"'
            ) in response.json()["detail"]
        assert client.get("/api/health").status_code == 200


@pytest.fixture
def offline():
    address = f"tcp://127.0.0.1:{free_port()}"
    with web(address, enable_auth=True, auth_token="right") as client:
        yield client


def test_the_console_is_packaged(tmp_path):
    if shutil.which("uv") is None:
        pytest.skip("uv is not installed")
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path), str(ROOT)],
        check=True,
        capture_output=True,
    )
    (wheel,) = tmp_path.glob("*.whl")
    archive = zipfile.ZipFile(wheel)
    names = archive.namelist()
    # The page and every file it asks for, plus the licenses.
    app = "PyOrchestrate/web_interface/app"
    page = archive.read(f"{app}/index.html").decode()
    assets = re.findall(r'(?:src|href)="/(assets/[^"]+)"', page)
    assert assets
    assert {f"{app}/{name}" for name in assets} <= set(names)
    assert any(name.endswith(".woff2") for name in names)
    assert f"{app}/THIRD_PARTY_LICENSES.txt" in names


def test_control_also_needs_the_permission_of_the_orchestrator(engine, monkeypatch):
    handler = engine.command_interface.command_handler
    monkeypatch.setattr(handler, "allowed_commands", {"get_manifest", "commands"})
    with web(engine.config.command_zmq_address, allow_control=True) as client:
        state = read(client)
        assert state["can_apply"] is False
        assert "allow: development" in state["read_only"]
    with web(engine.config.command_zmq_address) as client:
        assert "--allow-control" in read(client)["read_only"]


def test_a_slow_preview_is_not_a_missing_orchestrator(engine, monkeypatch):
    release.clear()
    monkeypatch.setattr(manifest_api, "APPLY_TIMEOUT", 0.3)

    def block(document):
        document["deployments"]["standalone"]["config"]["label"] = "blocking"

    with web(engine.config.command_zmq_address, allow_control=True) as client:
        text = changed(read(client)["yaml"], block)
        try:
            response = post(client, "preview", text, 1)
        finally:
            release.set()
        assert response.status_code == 503
        assert "No answer within 0.3 s" in response.json()["detail"]


def test_a_lone_surrogate_is_answered(offline):
    headers = {"Authorization": "Bearer right"}
    body = {"yaml": 'configMaps: {a: {b: "\\ud800"}}'}
    response = offline.post("/api/manifest/draft", json=body, headers=headers)
    assert response.status_code == 200
    assert "ud800" in response.text
