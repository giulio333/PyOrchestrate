"""The `connections` command: what an orchestrator is made of, and who calls whom."""

from collections.abc import Iterator
import json
import time

import pytest

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    ServiceSpec,
)
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import CapabilityError, capability
from PyOrchestrate.core.utilities.command_handler import CommandPermissions
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec
from test.submitting import invoke
from test.test_agent_classes_command import refusal, running, send
from test.test_workload_lifecycle import wait_for

SECRET = "s3cr3t-value"
FILE = "test_connections_command.py"


class Resident(BaseThreadAgent):
    """Stays until it is stopped."""

    class Config(BaseThreadAgent.Config):
        site: str = "nowhere"

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Store(Resident):
    @capability(description="Keep a value")
    def save(self, value: str) -> str:
        return value


class Collector(Resident):
    """Calls a Service that is there and one that is not."""

    def execute(self):
        self.call_service("store", "save", {"value": self.config.site})
        try:
            self.call_service("archive", "save", {"value": self.config.site})
        except CapabilityError:
            pass
        super().execute()


class NewCollector(Resident):
    def later(self):
        self.call_service("store", "missing", {})


class Once(Resident):
    def execute(self):
        BaseThreadAgent.execute(self)


def line_of(cls: type, method: str, offset: int) -> int:
    return getattr(cls, method).__code__.co_firstlineno + offset


ROUTE = RouteSpec(service="store", capabilities=("save",), path="/store")
FROM_SITE = {"site": ConfigMapRef("place", "site")}


@pytest.fixture
def engine() -> Iterator[Orchestrator]:
    with running(gateway=GatewayConfig(routes=(ROUTE,), port=0)) as orchestrator:
        yield orchestrator


def settle(engine: Orchestrator, name: str, replicas: int = 1) -> None:
    wait_for(lambda: engine.workload(name).ready == replicas)


@pytest.fixture
def scene(engine: Orchestrator) -> Orchestrator:
    """`collector` has called `store`, and has been refused by `archive`."""
    engine.apply_config_map(ConfigMapSpec("place", {"site": SECRET}))
    engine.apply_service(ServiceSpec("store", "publisher"))
    engine.apply(DeploymentSpec("publisher", Store, 1))
    settle(engine, "publisher")
    template = AgentTemplate(Collector, config_refs=FROM_SITE)
    engine.apply(DeploymentSpec("collector", template, 1))
    wait_for(lambda: engine.capability_broker.traffic().refusals)
    return engine


def workload(engine: Orchestrator, name: str) -> dict:
    found = send(engine, "connections")["workloads"]
    return next(item for item in found if item["name"] == name)


def test_an_empty_orchestrator():
    with running() as engine:
        before = time.time()
        data = send(engine, "connections")

    assert before <= data.pop("now") <= time.time()
    assert data == {
        "instance": engine.instance_id,
        "gateway": None,
        "commands": engine.config.command_zmq_address,
        "clients": [],
        "routes": [],
        "services": [],
        "config_maps": [],
        "workloads": [],
        "calls": [],
        "refused": [],
    }


def test_tells_what_is_connected(scene):
    data = send(scene, "connections")

    host, port = scene.gateway_address
    assert data["gateway"] == {"host": host, "port": port}
    assert data["routes"] == [
        {"address": "/store", "service": "store", "capabilities": ["save"]}
    ]
    assert data["services"] == [{"name": "store", "workload": "publisher"}]
    assert data["config_maps"] == ["place"]
    written = {"capability": "save", "file": FILE}
    assert data["workloads"] == [
        {
            "name": "collector",
            "type": "deployment",
            "classes": ["Collector"],
            "capabilities": [],
            "config_maps": ["place"],
            "written_calls": [
                {
                    "service": "store",
                    "line": line_of(Collector, "execute", 1),
                    **written,
                },
                {
                    "service": "archive",
                    "line": line_of(Collector, "execute", 3),
                    **written,
                },
            ],
        },
        {
            "name": "publisher",
            "type": "deployment",
            "classes": ["Store"],
            "capabilities": ["save"],
            "config_maps": [],
            "written_calls": [],
        },
    ]


def test_tells_the_calls_and_the_refusals(scene):
    data = send(scene, "connections")

    (call,), (refused,) = data["calls"], data["refused"]
    assert call.pop("last") <= data["now"] and refused.pop("last") <= data["now"]
    caller = {"kind": "workload", "name": "collector"}
    assert call == {
        "from": caller,
        "service": "store",
        "workload": "publisher",
        "capability": "save",
        "count": 1,
        "expected": None,
        "failed": None,
        "running": 0,
    }
    assert refused == {"from": caller, "service": "archive", "count": 1, "code": 404}


def test_no_value_is_told(scene):
    # In a ConfigMap, passed as an argument and returned by the capability.
    assert SECRET not in json.dumps(send(scene, "connections"))


def test_a_job_tells_its_config_maps(engine):
    engine.apply_config_map(ConfigMapSpec("place", {"site": "here"}))
    engine.apply(JobSpec("once", AgentTemplate(Once, config_refs=FROM_SITE)))
    wait_for(lambda: engine.workload("once").result is not None)

    job = workload(engine, "once")
    assert (job["type"], job["config_maps"]) == ("job", ["place"])


def test_a_capability_nobody_declares_has_no_name(engine):
    engine.apply(DeploymentSpec("publisher", Store, 0))
    engine.apply(DeploymentSpec("collector", NewCollector, 0))
    (call,) = workload(engine, "collector")["written_calls"]
    assert (call["service"], call["capability"]) == ("store", "missing")

    engine.apply_service(ServiceSpec("store", "publisher"))
    (call,) = workload(engine, "collector")["written_calls"]
    assert (call["service"], call["capability"]) == ("store", None)


def test_a_rollout_joins_the_two_classes(scene):
    settle(scene, "collector")
    scene.apply(DeploymentSpec("collector", NewCollector, 1))

    found = workload(scene, "collector")
    assert found["classes"] == ["NewCollector", "Collector"]
    assert [call["service"] for call in found["written_calls"]] == [
        "store",
        "store",
        "archive",
    ]


def test_what_is_gone_is_left_out(scene):
    broker = scene.capability_broker
    arguments = {"value": "x"}
    broker.invoke_service(
        "store",
        "save",
        arguments,
        allow_side_effects=False,
        deadline=time.time() + 5,
        route="/store",
    )
    invoke(scene, "store", "save", arguments, client="cli")
    assert len(send(scene, "connections")["calls"]) == 3

    scene.replace_routes(())
    scene.remove("collector")
    wait_for(lambda: len(scene.workloads()) == 1)

    data = send(scene, "connections")
    assert [call["from"] for call in data["calls"]] == [
        {"kind": "client", "name": "cli"}
    ]
    assert data["refused"] == []

    scene.remove("publisher")
    wait_for(lambda: not scene.workloads())
    assert send(scene, "connections")["calls"] == []


def test_tells_the_clients_seen(engine):
    assert engine.command_interface is not None
    engine.command_interface.clients_seen.update({"mcp_server": 2.0, "cli": 1.0})

    assert send(engine, "connections")["clients"] == [
        {"name": "cli", "last": 1.0},
        {"name": "mcp_server", "last": 2.0},
    ]


def test_takes_no_arguments(engine):
    assert refusal(lambda: send(engine, "connections", ["x"])).code == 400


@pytest.mark.parametrize(
    "preset",
    ["ALL_COMMANDS", "PRODUCTION", "DEVELOPMENT", "READ_ONLY", "MONITORING"],
)
def test_every_preset_allows_it(preset):
    assert "connections" in getattr(CommandPermissions, preset)
