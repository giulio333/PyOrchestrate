import pytest
from fastapi import HTTPException

from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate import client as client_module
from PyOrchestrate.web_interface.server import (
    OrchestratorClient,
    WebServerConfig,
    create_app,
)


@pytest.fixture
def orchestrator(address):
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
            allowed_commands={"console": "development"},
        ),
        name="web_orchestrator",
    )

    yield result

    result.shutdown()


class SilentChannel:
    """A channel that accepts the request and never answers it.

    Standing in for an orchestrator that is not listening: the real one keeps
    the caller waiting for the full `send_and_receive` timeout, which is the
    only reason this is not driven over a socket.
    """

    def __init__(self, address):
        pass

    def send_and_receive(self, msg, timeout):
        return None

    def close(self):
        pass


def test_web_server_defaults_to_cli_zmq_address():
    config = WebServerConfig()

    assert config.port == 8000
    assert config.socket_path == "tcp://127.0.0.1:5555"


def test_web_server_only_exposes_supported_orchestrator_routes():
    app = create_app(WebServerConfig())
    routes = {route.path for route in app.routes}

    assert "/api/orchestrator/status" in routes
    assert "/api/orchestrator/stats" in routes
    assert "/api/orchestrator/report" not in routes


def test_the_client_returns_the_payload_of_a_running_orchestrator(
    orchestrator, address
):
    payload = OrchestratorClient(address).send_command("status")

    assert payload["status"] == "success"
    assert payload["data"]["command_zmq_address"] == address


def test_an_unreachable_orchestrator_is_reported_as_unavailable(monkeypatch):
    """The 503 was raised inside the try that answers 500, and lost to it."""
    monkeypatch.setattr(client_module, "CommandConnection", SilentChannel)

    with pytest.raises(HTTPException) as error:
        OrchestratorClient("tcp://127.0.0.1:5999").send_command("ps")

    assert error.value.status_code == 503
    assert error.value.detail == (
        "Cannot connect to orchestrator at tcp://127.0.0.1:5999"
    )


def test_a_transport_failure_is_still_reported_as_a_server_error():
    with pytest.raises(HTTPException) as error:
        OrchestratorClient("not-a-zmq-address").send_command("ps")

    assert error.value.status_code == 500
    assert error.value.detail.startswith("Communication error:")


def test_a_command_error_is_returned_as_a_payload_not_as_a_status_code(
    orchestrator, address
):
    """The interface is a passthrough: failures keep their structured payload."""
    payload = OrchestratorClient(address).send_command("status", ["ghost"])

    assert payload["status"] == "error"
    assert payload["code"] == 404
    assert payload["error"] == "Agent ghost not found"


def test_web_scale_updates_the_shared_workload_snapshot(orchestrator, address):
    from fastapi.testclient import TestClient

    from PyOrchestrate import AgentTemplate, DeploymentSpec
    from test.test_workload_lifecycle import Finite

    orchestrator.start()
    orchestrator.apply(DeploymentSpec("app", AgentTemplate(Finite), 0))
    with TestClient(create_app(WebServerConfig(socket_path=address))) as reader:
        assert (
            reader.post("/api/workloads/app/scale", json={"replicas": 1}).status_code
            == 403
        )
    with TestClient(
        create_app(WebServerConfig(socket_path=address, allow_control=True))
    ) as writer:
        response = writer.post("/api/workloads/app/scale", json={"replicas": 1})
        assert response.status_code == 200
        assert response.json()["data"]["desired_replicas"] == 1
        assert writer.get("/api/workloads/absent").status_code == 404
        assert (
            writer.post("/api/workloads/app/scale", json={"replicas": True}).status_code
            == 400
        )
    assert orchestrator.workload("app").desired_replicas == 1


def test_web_run_needs_control_and_passes_on_a_refusal(orchestrator, address):
    from fastapi.testclient import TestClient

    from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec
    from test.test_workload_lifecycle import Finite, wait_for

    orchestrator.start()
    orchestrator.apply(DeploymentSpec("app", AgentTemplate(Finite), 0))
    first = orchestrator.apply(JobSpec("job", AgentTemplate(Finite)))
    wait_for(lambda: orchestrator.workload("job").result is not None)
    with TestClient(create_app(WebServerConfig(socket_path=address))) as reader:
        refused = reader.post("/api/workloads/job/run")
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Workload control is disabled"
    assert orchestrator.workload("job").workload_id == first.workload_id

    with TestClient(
        create_app(WebServerConfig(socket_path=address, allow_control=True))
    ) as writer:
        accepted = writer.post("/api/workloads/job/run")
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["data"]["workload_id"] != str(first.workload_id)
        assert writer.post("/api/workloads/app/run").status_code == 409
        assert writer.post("/api/workloads/absent/run").status_code == 404
        # As for a cancel: "Try it out" sends the type a browser needs.
        paths = writer.get("/openapi.json").json()["paths"]
    run, cancel = (
        paths[f"/api/workloads/{{name}}/{action}"]["post"]
        for action in ("run", "cancel")
    )
    assert run["requestBody"] == cancel["requestBody"]
