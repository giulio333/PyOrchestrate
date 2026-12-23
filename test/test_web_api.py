"""Every address of the web API answers JSON, whatever the client asks for."""

from tempfile import TemporaryDirectory

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec
from PyOrchestrate.web_interface.server import WebServerConfig, create_app
from test.test_web_console import running, web
from test.test_workload_lifecycle import Finite

GET_ROUTES = sorted(
    route.path
    for route in create_app(WebServerConfig()).routes
    if isinstance(route, APIRoute)
    and "GET" in route.methods
    and route.path.startswith("/api/")
)
# Different in every answer, whoever asks.
VOLATILE = {"request_id", "timestamp", "now"}


def stable(value):
    """The part of a payload that two equal requests share."""
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [stable(item) for item in value]
    return value


def answer(client: TestClient, path: str) -> tuple:
    """Ask in the three ways a client can, and return the one answer."""
    responses = [
        client.get(path, headers={"Accept": "text/html"}),
        client.get(path, params={"format": "json"}),
        client.get(path),
    ]
    seen = [
        (
            response.status_code,
            response.headers["content-type"].partition(";")[0],
            (
                stable(response.json())
                if "json" in response.headers["content-type"]
                else 0
            ),
        )
        for response in responses
    ]
    assert seen[0] == seen[1] == seen[2]
    return seen[0]


@pytest.fixture(scope="module")
def client():
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("app", AgentTemplate(Finite), 0))
        with web(orchestrator.config.command_zmq_address) as result:
            yield result


@pytest.mark.parametrize("route", GET_ROUTES)
def test_every_get_route_answers_the_same_json(client, route):
    path = route.replace("{agent_name}", "ghost").replace("{name}", "app")

    status, media_type, _ = answer(client, path)

    assert (status, media_type) == (200, "application/json")


def test_a_failed_monitoring_command_is_still_a_200(client):
    status, media_type, body = answer(client, "/api/agents/ghost")

    assert (status, media_type) == (200, "application/json")
    assert (body["status"], body["code"]) == ("error", 404)


def test_an_unknown_workload_is_a_404(client):
    status, media_type, body = answer(client, "/api/workloads/absent")

    assert (status, media_type) == (404, "application/json")
    assert body["status"] == "error"


def test_a_refused_workload_list_is_a_403():
    with running({"status"}) as orchestrator:
        with web(orchestrator.config.command_zmq_address) as client:
            status, media_type, body = answer(client, "/api/workloads")

    assert (status, media_type) == (403, "application/json")
    assert body["status"] == "error"


def test_health_needs_the_token_when_there_is_one():
    with TemporaryDirectory(prefix="pyo-", dir="/tmp") as directory:
        with web(
            f"ipc://{directory}/nobody", enable_auth=True, auth_token="secret"
        ) as client:
            anonymous = client.get("/api/health")
            known = client.get(
                "/api/health", headers={"Authorization": "Bearer secret"}
            )

    assert anonymous.status_code == 401
    assert known.json() == {"status": "healthy", "service": "pyorchestrate-web"}
