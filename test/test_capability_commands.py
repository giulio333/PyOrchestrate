"""The `capabilities` and `invoke` commands of the command interface."""

import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

import pytest

from PyOrchestrate.client import request
from PyOrchestrate import AgentTemplate, DeploymentSpec
from PyOrchestrate.core.agent import LoopingThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.command_handler import CommandPermissions

PORTS = iter(range(5680, 5700))


class Sensors(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Current readings by zone.")
    def current(self) -> dict[str, float]:
        return {"A": 41.0, "B": 18.0}

    @capability(description="Echo a zone.")
    def echo(self, zone: str) -> str:
        return zone


class Valve(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Open the valve of a zone.", side_effects=True)
    def open(self, zone: str) -> str:
        return f"open {zone}"


class Plain(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)


def wait_for(condition: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.02)


@contextmanager
def serving(allowed_commands: Any = None) -> Iterator[tuple[Orchestrator, str]]:
    """A DAEMON orchestrator with its command interface on a port of its own."""
    address = f"tcp://127.0.0.1:{next(PORTS)}"
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
            allowed_commands=allowed_commands,
            check_interval=0.1,
        ),
        name="commands_orchestrator",
    )
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("sensors", AgentTemplate(Sensors), 1))
    orchestrator.apply(DeploymentSpec("valve", AgentTemplate(Valve), 1))
    orchestrator.apply(DeploymentSpec("plain", AgentTemplate(Plain), 1))
    joiner = threading.Thread(target=orchestrator.join, daemon=True)
    joiner.start()
    try:
        for name in ("sensors", "valve"):
            wait_for(lambda: orchestrator.capability_broker.is_ready(name))
        yield orchestrator, address
    finally:
        orchestrator.shutdown()
        joiner.join(timeout=10)


def send(address: str, command: str, args: list | None = None) -> dict:
    return request(address, command, args, sender="test", timeout=10.0)


@pytest.fixture
def orch() -> Iterator[str]:
    with serving() as (_, address):
        yield address


def test_capabilities_lists_agents_with_schema_and_state(orch):
    response = send(orch, "capabilities")

    assert response["status"] == "success"
    agents = {entry["name"]: entry for entry in response["data"]["agents"]}
    assert set(agents) == {"sensors", "valve"}  # Plain declares nothing
    sensors = agents["sensors"]
    assert sensors["ready"] is True
    assert sensors["state"] == "running"
    names = {spec["name"] for spec in sensors["capabilities"]}
    assert names == {"current", "echo"}
    assert all("description" in spec for spec in sensors["capabilities"])


def test_capabilities_of_one_agent(orch):
    response = send(orch, "capabilities", ["valve"])

    assert [a["name"] for a in response["data"]["agents"]] == ["valve"]


def test_capabilities_of_unknown_agent_is_404(orch):
    response = send(orch, "capabilities", ["nobody"])

    assert response["status"] == "error"
    assert response["code"] == 404


def test_invoke_returns_result_payload(orch):
    response = send(orch, "invoke", ["sensors", "current"])

    assert response["status"] == "success"
    assert response["data"] == {
        "agent": "sensors",
        "capability": "current",
        "result": {"A": 41.0, "B": 18.0},
    }


def test_invoke_passes_arguments(orch):
    response = send(orch, "invoke", ["sensors", "echo", {"zone": "A"}])

    assert response["data"]["result"] == "A"


def test_invoke_unknown_capability_is_404(orch):
    assert send(orch, "invoke", ["sensors", "nope"])["code"] == 404


def test_invoke_side_effects_needs_invoke_control():
    with serving({"invoke", "capabilities"}) as (_, address):
        denied = send(address, "invoke", ["valve", "open", {"zone": "A"}])
        assert denied["status"] == "error"
        assert denied["code"] == 403
    with serving({"invoke", "invoke-control"}) as (_, address):
        granted = send(address, "invoke", ["valve", "open", {"zone": "A"}])
        assert granted["status"] == "success"
        assert granted["data"]["result"] == "open A"


def test_production_preset_allows_reads_but_not_side_effects():
    with serving("production") as (_, address):
        assert send(address, "capabilities")["status"] == "success"
        assert send(address, "invoke", ["sensors", "current"])["status"] == "success"
        denied = send(address, "invoke", ["valve", "open", {"zone": "A"}])
        assert denied["code"] == 403


def test_default_none_allows_invoke_control(orch):
    allowed = send(orch, "commands")["data"]["allowed_commands"]

    assert "invoke-control" in allowed
    response = send(orch, "invoke", ["valve", "open", {"zone": "B"}])
    assert response["data"]["result"] == "open B"


def test_invoke_with_malformed_args_is_400(orch):
    assert send(orch, "invoke", ["sensors"])["code"] == 400
    assert send(orch, "invoke", ["sensors", "current", [1]])["code"] == 400
    assert send(orch, "invoke", [1, "current"])["code"] == 400
    assert send(orch, "invoke", [])["code"] == 400


def test_invoke_accepts_a_positive_timeout_as_fourth_argument(orch):
    response = send(orch, "invoke", ["sensors", "echo", {"zone": "C"}, 2.5])
    as_int = send(orch, "invoke", ["sensors", "current", {}, 3])

    assert response["status"] == "success"
    assert response["data"]["result"] == "C"
    assert as_int["status"] == "success"


def test_invoke_rejects_a_timeout_that_is_not_a_positive_number(orch):
    # One orchestrator for every value: each `orch` takes a port of PORTS.
    for timeout in (0, -1, -0.5, "5", None, True, [5], {}):
        response = send(orch, "invoke", ["sensors", "current", {}, timeout])

        assert response["status"] == "error", timeout
        assert response["code"] == 400, timeout
        assert "timeout" in response["error"].lower(), timeout

    too_many = send(orch, "invoke", ["sensors", "current", {}, 5, "extra"])
    assert too_many["code"] == 400
    assert "Usage" in too_many["error"]


def test_invoke_control_is_not_a_command(orch):
    response = send(orch, "invoke-control", ["valve", "open"])

    assert response["status"] == "error"
    assert response["code"] == 400
    assert "Unknown command" in response["error"]


def test_preset_contents():
    assert {"capabilities", "invoke", "invoke-control"} <= (
        CommandPermissions.ALL_COMMANDS
    )
    for name in ("production", "read_only"):
        preset = CommandPermissions.get_preset(name)
        assert {"capabilities", "invoke"} <= preset
        assert "invoke-control" not in preset
    monitoring = CommandPermissions.get_preset("monitoring")
    assert "capabilities" in monitoring
    assert "invoke" not in monitoring
    assert CommandPermissions.get_preset("development") == (
        CommandPermissions.ALL_COMMANDS
    )
