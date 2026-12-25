"""Who makes a call, as the command interface and the gateway tell it."""

from collections.abc import Iterator
from http.client import HTTPConnection
import json
import time

import pytest

from PyOrchestrate import DeploymentSpec, Orchestrator, ServiceSpec
from PyOrchestrate.client import request
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator.call_ledger import Caller
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec
from test.test_agent_classes_command import running
from test.test_workload_lifecycle import wait_for


class Worker(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Who answers")
    def identity(self) -> str:
        return self.name


ROUTES = (
    RouteSpec(service="reports", capabilities=("identity",), path="/reports"),
    RouteSpec(service="reports", capabilities=("identity",), hostname="reports.test"),
)


@pytest.fixture
def engine() -> Iterator[Orchestrator]:
    with running(gateway=GatewayConfig(routes=ROUTES, port=0)) as orchestrator:
        orchestrator.apply_service(ServiceSpec("reports", "workers"))
        orchestrator.apply(DeploymentSpec("workers", Worker, 1))
        wait_for(lambda: orchestrator.workload("workers").ready == 1)
        yield orchestrator


def ask(engine: Orchestrator, sender: str, command: str, args: list | None = None):
    address = engine.config.command_zmq_address
    return request(address, command, args, sender=sender, timeout=5)


def seen(engine: Orchestrator) -> dict[str, float]:
    assert engine.command_interface is not None
    return engine.command_interface.clients_seen


def callers(engine: Orchestrator) -> set[Caller]:
    return {item.caller for item in engine.capability_broker.traffic().calls}


def test_remembers_when_it_saw_each_client(engine):
    before = time.time()
    for sender in ("cli", "mcp_server", "mine", "yours"):
        assert ask(engine, sender, "status")["status"] == "success"

    assert set(seen(engine)) == {"cli", "mcp_server", "other"}
    assert all(before <= at <= time.time() for at in seen(engine).values())


def test_a_request_that_makes_no_sense_is_not_a_client_seen(engine):
    answer = ask(engine, "cli", "status", args={"not": "a list"})  # type: ignore[arg-type]

    assert answer["status"] == "error"
    assert seen(engine) == {}


def test_an_invoke_names_its_client(engine):
    answer = ask(engine, "mcp_server", "invoke", ["reports", "identity"])

    assert answer["data"]["result"] == "workers"
    assert callers(engine) == {Caller("client", "mcp_server")}


def test_the_gateway_names_the_route(engine):
    host, port = engine.gateway_address
    for path, name in (("/reports", "localhost"), ("/", "reports.test")):
        client = HTTPConnection(host, port, timeout=5)
        client.request(
            "POST",
            path,
            json.dumps({"capability": "identity", "arguments": {}}),
            {"Content-Type": "application/json", "Host": name},
        )
        response = client.getresponse()
        assert response.status == 200, response.read()
        client.close()

    assert callers(engine) == {
        Caller("route", "/reports"),
        Caller("route", "reports.test"),
    }
