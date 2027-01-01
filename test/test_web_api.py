"""Every address of the web API answers JSON, whatever the client asks for."""

import re
from tempfile import TemporaryDirectory
from threading import Event

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.web_interface.server import WebServerConfig, create_app
from test.submitting import TEMPORARY, socket_address
from test.test_web_console import running, web
from test.test_workload_lifecycle import Finite, wait_for

GET_ROUTES = sorted(
    route.path
    for route in create_app(WebServerConfig()).routes
    if isinstance(route, APIRoute)
    and "GET" in route.methods
    and route.path.startswith("/api/")
)
# The routes themselves, not the schema: one of them is left out of it.
API_ROUTES = sorted(
    (method, route.path)
    for route in create_app(WebServerConfig()).routes
    if isinstance(route, APIRoute) and route.path.startswith("/api/")
    for method in route.methods
)
# Different in every answer, whoever asks.
VOLATILE = {"request_id", "timestamp", "now", "last"}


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
    path = route.replace("{agent_name}", "ghost").replace("{name:path}", "app")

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


release = Event()


class Client(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        api_key: str
        region = "the-default-region"

    config: Config

    def execute(self):
        super().execute()
        release.wait(10)


def test_no_answer_has_the_values_of_a_config():
    """Any of them may be a secret. A manifest has those it can write, and says so."""
    paths = [path for path in GET_ROUTES if "{" not in path and path != "/api/manifest"]
    release.clear()
    with running() as orchestrator:
        template = AgentTemplate(Client, config=Client.Config(api_key="sk-secret"))
        orchestrator.apply(DeploymentSpec("app", template, 1))
        try:
            wait_for(lambda: orchestrator.workload("app").active == 1)
            with web(orchestrator.config.command_zmq_address) as client:
                answers = {path: client.get(path) for path in paths}
        finally:
            release.set()

    assert [
        agent["agent_name"] for agent in answers["/api/agents"].json()["data"]["agents"]
    ] == ["app"]
    for path, response in answers.items():
        assert response.status_code == 200, path
        assert "sk-secret" not in response.text, path
        assert "the-default-region" not in response.text, path


@pytest.mark.parametrize(
    "path",
    [
        "/api/orchestrator/status",
        "/api/orchestrator/stats",
        "/api/agents",
        "/api/agents/ghost",
        "/api/history",
        "/api/history/stats",
    ],
)
def test_every_passed_on_answer_keeps_every_key(monkeypatch, path):
    nested = {"_sales": {"_sa": 1}}

    with running() as orchestrator:
        handler = orchestrator.command_interface.command_handler
        monkeypatch.setattr(handler, "execute_command", lambda *a, **k: nested)
        with web(orchestrator.config.command_zmq_address) as client:
            body = client.get(path).json()

    assert body["data"] == nested


def test_health_needs_the_token_when_there_is_one():
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as directory:
        with web(
            socket_address(directory, "nobody"), enable_auth=True, auth_token="secret"
        ) as client:
            anonymous = client.get("/api/health")
            known = client.get(
                "/api/health", headers={"Authorization": "Bearer secret"}
            )

    assert anonymous.status_code == 401
    assert known.json() == {"status": "healthy", "service": "pyorchestrate-web"}


def test_every_address_of_the_api_needs_the_token_when_there_is_one():
    statuses = {}
    with running() as orchestrator:
        with web(
            orchestrator.config.command_zmq_address,
            enable_auth=True,
            auth_token="secret",
            allow_control=True,
        ) as client:
            for method, path in API_ROUTES:
                url = re.sub(r"\{.*?\}", "ghost", path)
                statuses[method, path] = [
                    client.request(method, url, headers=headers).status_code
                    for headers in (
                        {},
                        {"Authorization": "Bearer wrong"},
                        {"Authorization": "Bearer secret"},
                    )
                ]

    # The address that is not in the schema, and one that changes something.
    assert ("GET", "/api/workloads/") in statuses
    assert ("POST", "/api/workloads/{name:path}/scale") in statuses
    for route, (anonymous, wrong, known) in statuses.items():
        assert (anonymous, wrong) == (401, 401), route
        assert known != 401, route


def test_the_token_is_no_parameter_of_the_addresses():
    """It was an optional one in the query, never read, where no token is asked."""
    paths = create_app(WebServerConfig()).openapi()["paths"]

    assert [
        path
        for path, methods in paths.items()
        for operation in methods.values()
        for parameter in operation.get("parameters", [])
        if parameter["name"] == "token"
    ] == []
