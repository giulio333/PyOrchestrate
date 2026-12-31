"""The `agent_classes` command, and the settings `status` tells."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
from tempfile import TemporaryDirectory

import pytest

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator, ServiceSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator import RunMode, agent_classes
from PyOrchestrate.core.utilities.command_handler import (
    CommandException,
    CommandPermissions,
)
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec
from test.submitting import TEMPORARY, socket_address
from test.test_rollout import Server
from test.test_workload_lifecycle import Finite, wait_for


class Reports(Server):
    """Answers over HTTP."""

    @capability(description="The state")
    def state(self) -> str:
        return "fine"


def made() -> type[BaseThreadAgent]:
    class Made(Server):
        pass

    return Made


@contextmanager
def running(**options: object) -> Iterator[Orchestrator]:
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as directory:
        settings: dict = {"max_workers": 5, "min_ready_time": 0.1, **options}
        engine = Orchestrator(
            Orchestrator.Config(
                run_mode=RunMode.DAEMON,
                command_zmq_address=settings.pop(
                    "command_zmq_address", socket_address(directory)
                ),
                **settings,
            )
        )
        engine.start()
        try:
            yield engine
        finally:
            engine.shutdown()


@pytest.fixture
def engine() -> Iterator[Orchestrator]:
    with running() as orchestrator:
        yield orchestrator


def send(engine: Orchestrator, command: str, args: list | None = None) -> dict:
    assert engine.command_interface is not None
    handler = engine.command_interface.command_handler
    return json.loads(json.dumps(handler.execute_command(command, args or [])))


def refusal(call: Callable[[], object]) -> CommandException:
    with pytest.raises(CommandException) as caught:
        call()
    return caught.value


def used(engine: Orchestrator, workload: str) -> dict[str, bool]:
    """The classes a workload runs, and whether each one is the current."""
    return {
        entry["name"]: item["current"]
        for entry in send(engine, "agent_classes")["classes"]
        for item in entry["workloads"]
        if item["name"] == workload
    }


def test_classes_of_deployments_and_jobs(engine):
    assert send(engine, "agent_classes")["classes"] == []
    engine.apply(DeploymentSpec("web", Server, 2))
    engine.apply(DeploymentSpec("spare", Server, 0))
    engine.apply(JobSpec("once", Finite))
    wait_for(lambda: engine.workload("once").result is not None)

    data = send(engine, "agent_classes")

    assert {item["name"]: item["workloads"] for item in data["classes"]} == {
        "Server": [
            {"name": "web", "type": "deployment", "current": True},
            {"name": "spare", "type": "deployment", "current": True},
        ],
        "Finite": [{"name": "once", "type": "job", "current": True}],
    }
    assert data["instance"] == engine.instance_id
    assert (data["services"], data["routes"]) == ([], [])
    server = data["classes"][0]
    assert server["id"] == "test.test_rollout.Server" and server["error"] is None
    assert [step["name"] for step in server["life_cycle"]][:2] == ["setup", "execute"]
    assert server["checks"][0]["code"] == "docstrings-missing"


def test_a_rollout_shows_both_classes(engine):
    engine.apply(DeploymentSpec("swap", Server, 1))
    wait_for(lambda: engine.workload("swap").ready == 1)
    engine.apply(DeploymentSpec("swap", Reports, 1))
    assert used(engine, "swap") == {"Reports": True, "Server": False}
    engine.rollout("swap")
    wait_for(
        lambda: [c.revision for c in engine.workload("swap").instance_revisions] == [2]
    )
    assert used(engine, "swap") == {"Reports": True}


def test_removed_workload_leaves_the_list(engine):
    engine.apply(DeploymentSpec("web", Server, 1))
    wait_for(lambda: engine.workload("web").ready == 1)
    engine.remove("web")
    wait_for(lambda: not engine.workloads())
    assert send(engine, "agent_classes")["classes"] == []


def test_one_class_by_name_or_id(engine):
    engine.apply(DeploymentSpec("web", Server, 0))
    engine.apply(DeploymentSpec("reports", Reports, 0))
    by_name = send(engine, "agent_classes", ["Server"])["classes"]
    assert [item["name"] for item in by_name] == ["Server"]
    by_id = send(engine, "agent_classes", ["test.test_rollout.Server"])["classes"]
    assert by_id == by_name
    assert refusal(lambda: send(engine, "agent_classes", ["Ghost"])).code == 404
    for wrong in ([1], ["Server", "Reports"]):
        assert refusal(lambda: send(engine, "agent_classes", wrong)).code == 400


def test_same_name_twice(engine):
    first, second = made(), made()
    engine.apply(DeploymentSpec("first", first, 0))
    engine.apply(DeploymentSpec("second", second, 0))
    ids = [item["id"] for item in send(engine, "agent_classes")["classes"]]
    base = f"{__name__}.made.<locals>.Made"
    assert ids == [base, f"{base}#2"]

    ambiguous = refusal(lambda: send(engine, "agent_classes", ["Made"]))
    assert ambiguous.code == 409 and all(item in str(ambiguous) for item in ids)
    one = send(engine, "agent_classes", [f"{base}#2"])["classes"]
    assert one[0]["workloads"][0]["name"] == "second"

    engine.remove("first")
    wait_for(lambda: len(engine.workloads()) == 1)
    kept = send(engine, "agent_classes")["classes"]
    assert [item["id"] for item in kept] == [f"{base}#2"]


def test_a_class_that_cannot_be_described(engine, monkeypatch):
    engine.apply(DeploymentSpec("web", Server, 0))
    engine.apply(DeploymentSpec("reports", Reports, 0))
    describe = agent_classes.describe_agent_class

    def fails_for_one(cls: type):
        if cls is Server:
            raise RuntimeError("s3cr3t")
        return describe(cls)

    monkeypatch.setattr(agent_classes, "describe_agent_class", fails_for_one)
    broken, whole = send(engine, "agent_classes")["classes"]
    assert broken == {
        "id": "test.test_rollout.Server",
        "name": "Server",
        "module": "test.test_rollout",
        "workloads": [{"name": "web", "type": "deployment", "current": True}],
        "error": "RuntimeError",
    }
    assert whole["doc"] == "Answers over HTTP."


def test_services_routes_and_status(monkeypatch):
    monkeypatch.setenv("TEST_GATEWAY_TOKEN", "s3cr3t")
    gateway = GatewayConfig(
        routes=(
            RouteSpec(service="reports", capabilities=("state",), path="/reports"),
        ),
        port=0,
        auth_token_env="TEST_GATEWAY_TOKEN",
    )
    with running(gateway=gateway) as engine:
        engine.apply(DeploymentSpec("reports", Reports, 1))
        engine.apply_service(ServiceSpec("reports", "reports"))
        data = send(engine, "agent_classes")
        assert data["services"] == [{"name": "reports", "workload": "reports"}]
        assert data["routes"] == [
            {"address": "/reports", "service": "reports", "capabilities": ["state"]}
        ]
        status = send(engine, "status")
        assert engine.gateway_address is not None
        assert status["gateway"] == f"127.0.0.1:{engine.gateway_address[1]}"
        assert "s3cr3t" not in json.dumps([status, data])


def test_status_tells_the_settings(engine):
    status = send(engine, "status")
    assert (status["run_mode"], status["min_ready_time"]) == ("daemon", 0.1)
    assert (status["allowed"], status["gateway"]) == ("all", None)
    assert status["max_workers"] == 5
    settings = Orchestrator.Config
    for name in (
        "check_interval",
        "agent_start_timeout",
        "agent_stop_timeout",
        "history_max_events",
        "history_max_calls",
    ):
        assert status[name] == getattr(settings, name)


@pytest.mark.parametrize(
    ("allowed", "told"),
    [("Production", "production"), ({"status", "ps"}, "custom")],
)
def test_status_tells_what_is_allowed(allowed, told):
    with running(allowed_commands=allowed) as engine:
        assert send(engine, "status")["allowed"] == told


def test_every_preset_allows_it():
    for name in ("production", "development", "read_only", "monitoring"):
        assert "agent_classes" in CommandPermissions.get_preset(name)
    with running(allowed_commands={"status"}) as engine:
        assert refusal(lambda: send(engine, "agent_classes")).code == 403
