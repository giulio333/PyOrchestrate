"""Workloads whose name takes more than one segment of a URL."""

from urllib.parse import quote

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec
from test.test_web_console import running, web
from test.test_workload_lifecycle import Finite, wait_for

SLASHED = "a/b <i>x</i>"
LIKE_A_ROUTE = "nightly/scale"


def path(name: str) -> str:
    return f"/api/workloads/{quote(name, safe='')}"


@pytest.mark.parametrize("name", [SLASHED, LIKE_A_ROUTE, "a/cancel"])
def test_a_name_with_a_slash_is_reached(name):
    with running({"console": "development"}) as engine:
        engine.apply(DeploymentSpec(name, AgentTemplate(Finite), 0))
        address = engine.config.command_zmq_address
        with web(address, allow_control=True) as client:
            read = client.get(path(name))
            scaled = client.post(f"{path(name)}/scale", json={"replicas": 0})

    assert read.status_code == 200, read.text
    assert read.json()["data"]["name"] == name
    assert scaled.status_code == 200, scaled.text
    assert scaled.json()["data"]["name"] == name


def test_a_job_with_a_slash_is_cancelled():
    with running({"console": "development"}) as engine:
        engine.apply(JobSpec(SLASHED, AgentTemplate(Finite)))
        with web(engine.config.command_zmq_address, allow_control=True) as client:
            response = client.post(f"{path(SLASHED)}/cancel")

    assert response.status_code == 200, response.text
    assert response.json()["data"]["name"] == SLASHED


@pytest.mark.parametrize("name", [SLASHED, "a/run", "run"])
def test_a_job_with_a_slash_runs_again(name):
    with running({"console": "development"}) as engine:
        first = engine.apply(JobSpec(name, AgentTemplate(Finite)))
        wait_for(lambda: engine.workload(name).result is not None)
        with web(engine.config.command_zmq_address, allow_control=True) as client:
            response = client.post(f"{path(name)}/run")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["name"] == name
    assert data["workload_id"] != str(first.workload_id)


def test_the_other_routes_still_answer():
    with running({"console": "development"}) as engine:
        engine.apply(DeploymentSpec("plain", AgentTemplate(Finite), 0))
        with web(engine.config.command_zmq_address, allow_control=True) as client:
            listed = client.get("/api/workloads")
            trailing = client.get("/api/workloads/")
            read = client.get("/api/workloads/plain")
            unknown = client.get("/api/workloads/ghost")
            agents = client.get("/api/agents")
            console = client.get("/api/console")

    for response in (listed, trailing):
        assert response.status_code == 200, response.text
        assert [w["name"] for w in response.json()["data"]["workloads"]] == ["plain"]
    assert read.json()["data"]["name"] == "plain"
    assert unknown.status_code == 404
    assert agents.status_code == console.status_code == 200
