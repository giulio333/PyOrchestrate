"""Calling a capability from the web console, over a real orchestrator."""

from collections.abc import Iterator
from contextlib import contextmanager
import math

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator, ServiceSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import ServiceError, capability
from test.test_web_console import NO_CONTROL, running, web
from test.test_workload_lifecycle import wait_for


class Full(ServiceError):
    reason = "full"


class Store(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Double a number", side_effects=False)
    def double(self, value: int) -> int:
        return value * 2

    @capability(description="Keep a number", side_effects=True)
    def keep(self, value: int = 0) -> int:
        return value

    @capability(description="Always fails", side_effects=False)
    def fail(self) -> None:
        raise RuntimeError("broken")

    @capability(description="Has no value to give", side_effects=False)
    def average(self) -> float:
        return math.nan

    @capability(description="Always refuses", side_effects=False)
    def refuse(self) -> None:
        raise Full("No room", data={"most": 5})


@contextmanager
def store(allowed: str = "development") -> Iterator[Orchestrator]:
    with running({"console": allowed}) as orchestrator:
        orchestrator.apply(DeploymentSpec("store", AgentTemplate(Store), 1))
        orchestrator.apply_service(ServiceSpec("store", "store"))
        wait_for(lambda: orchestrator.workload("store").ready == 1)
        yield orchestrator


def call(orchestrator, capability_name, arguments=None, *, allow_control=True):
    address = orchestrator.config.command_zmq_address
    body = {"service": "store", "capability": capability_name}
    if arguments is not None:
        body["arguments"] = arguments
    with web(address, allow_control=allow_control) as client:
        return client.post("/api/invoke", json=body)


def test_returns_the_result_and_the_replica():
    with store() as orchestrator:
        response = call(orchestrator, "double", {"value": 21})

    assert response.status_code == 200, response.text
    assert response.json()["result"] == 42
    assert response.json()["replica"].startswith("store")


def test_calls_nothing_without_control():
    with store() as orchestrator:
        response = call(orchestrator, "double", {"value": 1}, allow_control=False)

    assert (response.status_code, response.json()["detail"]) == (403, NO_CONTROL)


@pytest.mark.parametrize(
    "name, arguments, code, said",
    [
        ("double", {"value": "one"}, 400, "value"),
        ("double", {}, 400, "Missing"),
        ("missing", {}, 404, "missing"),
        ("fail", {}, 500, "broken"),
        ("average", {}, 500, "at 'result': nan is not a finite number"),
    ],
)
def test_says_why_a_call_failed(name, arguments, code, said):
    with store() as orchestrator:
        response = call(orchestrator, name, arguments)

    assert response.status_code == code, response.text
    assert said in response.json()["detail"]


def test_side_effects_need_their_permission():
    with store("production") as orchestrator:
        refused = call(orchestrator, "keep", {"value": 1})
    with store("development") as orchestrator:
        allowed = call(orchestrator, "keep", {"value": 1})

    assert refused.status_code == 403, refused.text
    assert allowed.json()["result"] == 1


def test_tells_an_expected_error_whole():
    with store() as orchestrator:
        response = call(orchestrator, "refuse", {})
        bug = call(orchestrator, "fail", {})

    assert response.status_code == 422
    assert response.json() == {
        "detail": "No room",
        "reason": "full",
        "data": {"most": 5},
    }
    assert bug.json() == {"detail": "RuntimeError: broken"}
