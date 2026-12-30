"""The `capabilities` and `invoke` commands of the command interface."""

import json
import math
import re
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

import pytest

from PyOrchestrate.cli import CLIApplication
from PyOrchestrate.client import request
from PyOrchestrate import AgentTemplate, DeploymentSpec, ServiceSpec
from PyOrchestrate.core.agent import LoopingThreadAgent
from PyOrchestrate.core.capabilities import ServiceError, capability
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.command_handler import CommandPermissions
from test.submitting import free_address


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


class OutOfStock(ServiceError):
    """There are fewer pieces than asked.

    The data tells how many are left.
    """

    reason = "out_of_stock"


class Closed(ServiceError):
    reason = "closed"


class Shop(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Take pieces.", errors=[OutOfStock, Closed])
    def take(self) -> int:
        raise OutOfStock("Only 2 left", data={"left": 2})

    @capability(description="Close the shop.")
    def close(self) -> None:
        raise Closed("Closed today")

    @capability(description="Fail with a bug.")
    def bug(self) -> None:
        raise RuntimeError("broken")

    @capability(description="Average price, of nothing sold.")
    def average(self) -> float:
        return math.nan

    @capability(description="Discount a price.")
    def discount(self, price: float) -> float:
        return price / 2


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
    address = free_address()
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
    for name, workload in (("readings", "sensors"), ("taps", "valve")):
        orchestrator.apply_service(ServiceSpec(name, workload))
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
def scene() -> Iterator[tuple[Orchestrator, str]]:
    with serving() as both:
        yield both


@pytest.fixture
def orch(scene) -> str:
    return scene[1]


def listed(address: str, service: str) -> dict:
    return send(address, "capabilities", [service])["data"]["services"][0]


def names_of(entry: dict) -> set[str]:
    return {spec["name"] for spec in entry["capabilities"]}


def test_capabilities_lists_the_services(orch):
    response = send(orch, "capabilities")

    assert response["status"] == "success"
    services = {entry["name"]: entry for entry in response["data"]["services"]}
    assert list(services) == ["readings", "taps"]
    readings = services["readings"]
    assert readings["workload"] == "sensors"
    assert readings["replicas"] == [
        {"name": "sensors", "state": "running", "ready": True, "busy": False}
    ]
    assert names_of(readings) == {"current", "echo"}
    assert all("input_schema" in spec for spec in readings["capabilities"])
    assert response["data"]["without_service"] == []


def test_capabilities_tells_what_nobody_can_call(scene):
    orchestrator, address = scene
    orchestrator.remove_service("taps")

    data = send(address, "capabilities")["data"]

    assert [entry["name"] for entry in data["services"]] == ["readings"]
    # `plain` declares nothing, so there is nothing to call.
    assert data["without_service"] == ["valve"]


def test_capabilities_of_one_service(orch):
    data = send(orch, "capabilities", ["taps"])["data"]

    assert list(data) == ["services"]
    assert [entry["name"] for entry in data["services"]] == ["taps"]


def test_capabilities_of_unknown_service_is_404(orch):
    # The name of a workload is not the name of a Service.
    for name in ("nobody", "valve"):
        response = send(orch, "capabilities", [name])
        assert (response["status"], response["code"]) == ("error", 404)


def test_capabilities_of_several_replicas_are_listed_once(scene):
    orchestrator, address = scene
    orchestrator.scale("sensors", 2)
    wait_for(lambda: orchestrator.workload("sensors").ready == 2)

    entry = listed(address, "readings")

    assert len(entry["replicas"]) == 2
    assert len(entry["capabilities"]) == 2


def test_capabilities_stay_with_no_replica(scene):
    orchestrator, address = scene
    orchestrator.scale("sensors", 0)
    wait_for(lambda: orchestrator.memory.get_agent("sensors") is None)

    entry = listed(address, "readings")

    assert entry["replicas"] == []
    assert names_of(entry) == {"current", "echo"}


def test_capabilities_are_those_of_the_class_that_runs(scene):
    orchestrator, address = scene
    # Without a rollout the replica goes on with the class it has.
    orchestrator.apply(DeploymentSpec("sensors", AgentTemplate(Valve), 1))

    assert names_of(listed(address, "readings")) == {"current", "echo"}


def test_a_service_without_its_workload_has_nothing(scene):
    orchestrator, address = scene
    orchestrator.apply_service(ServiceSpec("empty", "nowhere"))

    entry = listed(address, "empty")

    assert (entry["replicas"], entry["capabilities"]) == ([], [])


def test_invoke_returns_result_payload(orch):
    response = send(orch, "invoke", ["readings", "current"])

    assert response["status"] == "success"
    assert response["data"] == {
        "service": "readings",
        "replica": "sensors",
        "capability": "current",
        "result": {"A": 41.0, "B": 18.0},
    }


def test_an_agent_cannot_be_called_by_name(orch):
    response = send(orch, "invoke", ["sensors", "current"])

    assert response["code"] == 404
    assert "Unknown Service 'sensors'" in response["error"]
    assert "ServiceSpec" in response["error"]


def test_invoke_an_exact_replica(scene):
    orchestrator, address = scene
    orchestrator.scale("sensors", 2)
    wait_for(lambda: orchestrator.workload("sensors").ready == 2)

    for replica in listed(address, "readings")["replicas"]:
        name = replica["name"]
        answer = send(address, "invoke", ["readings", "current", {}, None, name])
        assert answer["data"]["replica"] == name
    refused = send(address, "invoke", ["readings", "current", {}, None, "valve"])
    assert refused["code"] == 404


def test_every_invoke_is_in_the_history(scene):
    orchestrator, address = scene
    send(address, "invoke", ["readings", "echo", {"zone": "A"}])
    send(address, "invoke", ["readings", "echo", {"zone": 1}])

    done, refused = orchestrator.event_bus.event_store.last(
        n=10, event_name="CAPABILITY_INVOKED"
    )

    assert (done.category, done.agent, done.severity) == (
        "capability",
        "sensors",
        "INFO",
    )
    assert float(done.data.pop("duration_ms")) >= 0
    assert done.data == {
        "service": "readings",
        "source": "other",
        "capability": "echo",
        "side_effects": "False",
        "outcome": "ok",
        "args": '{"zone": "A"}',
    }
    # No replica took it.
    assert (refused.agent, refused.severity) == (None, "ERROR")
    assert refused.data["outcome"] == "400"


def test_a_refused_invoke_tells_if_it_would_have_had_side_effects(scene):
    orchestrator, address = scene
    send(address, "invoke", ["taps", "open", {"zone": 1}])
    send(address, "invoke", ["nowhere", "open", {"zone": "A"}])

    known, unknown = orchestrator.event_bus.event_store.last(
        n=10, event_name="CAPABILITY_INVOKED"
    )

    assert known.data["side_effects"] == "True"
    assert "side_effects" not in unknown.data


def test_invoke_passes_arguments(orch):
    response = send(orch, "invoke", ["readings", "echo", {"zone": "A"}])

    assert response["data"]["result"] == "A"


def test_invoke_unknown_capability_is_404(orch):
    assert send(orch, "invoke", ["readings", "nope"])["code"] == 404


def test_invoke_side_effects_needs_invoke_control():
    with serving({"invoke", "capabilities"}) as (_, address):
        denied = send(address, "invoke", ["taps", "open", {"zone": "A"}])
        assert denied["status"] == "error"
        assert denied["code"] == 403
    with serving({"invoke", "invoke-control"}) as (_, address):
        granted = send(address, "invoke", ["taps", "open", {"zone": "A"}])
        assert granted["status"] == "success"
        assert granted["data"]["result"] == "open A"


def test_production_preset_allows_reads_but_not_side_effects():
    with serving("production") as (_, address):
        assert send(address, "capabilities")["status"] == "success"
        assert send(address, "invoke", ["readings", "current"])["status"] == "success"
        denied = send(address, "invoke", ["taps", "open", {"zone": "A"}])
        assert denied["code"] == 403


def test_default_none_allows_invoke_control(orch):
    allowed = send(orch, "commands")["data"]["allowed_commands"]

    assert "invoke-control" in allowed
    response = send(orch, "invoke", ["taps", "open", {"zone": "B"}])
    assert response["data"]["result"] == "open B"


def test_invoke_with_malformed_args_is_400(orch):
    assert send(orch, "invoke", ["readings"])["code"] == 400
    assert send(orch, "invoke", ["readings", "current", [1]])["code"] == 400
    assert send(orch, "invoke", [1, "current"])["code"] == 400
    assert send(orch, "invoke", [])["code"] == 400


def test_invoke_accepts_a_positive_timeout_as_fourth_argument(orch):
    response = send(orch, "invoke", ["readings", "echo", {"zone": "C"}, 2.5])
    as_int = send(orch, "invoke", ["readings", "current", {}, 3])

    assert response["status"] == "success"
    assert response["data"]["result"] == "C"
    assert as_int["status"] == "success"


def test_invoke_rejects_a_timeout_that_is_not_a_positive_number(orch):
    for timeout in (0, -1, -0.5, "5", True, [5], {}, float("inf"), float("nan"), 1e10):
        response = send(orch, "invoke", ["readings", "current", {}, timeout])

        assert response["status"] == "error", timeout
        assert response["code"] == 400, timeout
        assert "timeout" in response["error"].lower(), timeout

    too_many = send(orch, "invoke", ["readings", "current", {}, 5, "sensors", "extra"])
    assert too_many["code"] == 400
    assert "Usage" in too_many["error"]
    assert send(orch, "invoke", ["readings", "current", {}, 5, 7])["code"] == 400
    too_long = send(orch, "invoke", ["readings", "current", {}, 2e9])
    assert "1000000000" in too_long["error"]
    assert send(orch, "invoke", ["readings", "current", {}, None])["code"] == 0


def test_invoke_control_is_not_a_command(orch):
    response = send(orch, "invoke-control", ["taps", "open"])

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


@pytest.fixture
def shop(scene) -> str:
    orchestrator, address = scene
    orchestrator.apply_service(ServiceSpec("shop", "shop"))
    orchestrator.apply(DeploymentSpec("shop", AgentTemplate(Shop), 1))
    wait_for(lambda: orchestrator.capability_broker.is_ready("shop"))
    return address


def printed(capfd, address: str, *arguments: str) -> str:
    capfd.readouterr()
    CLIApplication().run([*arguments, "--socket", address])
    return capfd.readouterr().out


def test_the_expected_errors_are_listed(shop, capfd):
    declared = {spec["name"]: spec for spec in listed(shop, "shop")["capabilities"]}
    assert [error["reason"] for error in declared["take"]["errors"]] == [
        "out_of_stock",
        "closed",
    ]
    lines = printed(capfd, shop, "capabilities", "shop").splitlines()
    table = [re.split(r"\s{2,}", line) for line in lines]
    at = table.index(["CAPABILITY", "EXPECTED ERROR", "MEANING"])
    assert table[at + 1 :] == [
        ["take", "out_of_stock", "There are fewer pieces than asked."],
        ["take", "closed", "-"],
    ]
    assert "EXPECTED ERROR" not in printed(capfd, shop, "capabilities", "taps")
    assert "EXPECTED ERROR" not in printed(capfd, shop, "capabilities")


def test_an_expected_error_answers_an_invoke(shop):
    answer = send(shop, "invoke", ["shop", "take"])
    assert (answer["status"], answer["code"]) == ("error", 422)
    assert answer["error"] == "Only 2 left"
    assert answer["reason"] == "out_of_stock"
    assert answer["error_data"] == {"left": 2}

    bug = send(shop, "invoke", ["shop", "bug"])
    assert (bug["code"], bug["error"]) == (500, "RuntimeError: broken")
    assert (bug["reason"], bug["error_data"]) == (None, None)


def test_the_cli_prints_an_expected_error(shop, capfd):
    out = printed(capfd, shop, "invoke", "shop", "take")
    assert out == 'Error [out_of_stock]: Only 2 left\n{\n  "left": 2\n}\n'
    out = printed(capfd, shop, "invoke", "shop", "close")
    assert out == "Error [closed]: Closed today\n"
    out = printed(capfd, shop, "invoke", "shop", "bug")
    assert out == "Error: RuntimeError: broken\n"
    out = json.loads(printed(capfd, shop, "invoke", "shop", "take", "--format", "json"))
    assert (out["reason"], out["error_data"]) == ("out_of_stock", {"left": 2})


def test_the_cli_refuses_a_number_that_is_not_finite(shop, capfd):
    command = ("invoke", "shop", "average", "--format", "json")
    out = json.loads(printed(capfd, shop, *command))
    assert (out["status"], out["code"]) == ("error", 500)
    assert out["error"].endswith("at 'result': nan is not a finite number")

    command = ("invoke", "shop", "discount", "--args", '{"price": NaN}')
    assert printed(capfd, shop, *command) == (
        "Error: Invalid argument 'price': nan is not a finite number\n"
    )
