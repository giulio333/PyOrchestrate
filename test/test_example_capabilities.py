"""
Runs examples/single_file/services/example_capabilities.py the way its docstring tells a reader to:
an orchestrator with the two garden agents, driven over the command interface.
"""

import importlib.util
import threading
import time
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import pytest

from PyOrchestrate.client import request

pytestmark = pytest.mark.slow

EXAMPLE = (
    Path(__file__).parent.parent
    / "examples"
    / "single_file"
    / "services"
    / "example_capabilities.py"
)


def load_example() -> ModuleType:
    spec = importlib.util.spec_from_file_location("example_capabilities", EXAMPLE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wait_for(condition: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.05)


@pytest.fixture
def send(address):
    """Run the garden, and return what sends it a command."""

    def send(command: str, args: list[Any] | None = None) -> dict[str, Any]:
        return request(address, command, args, sender="test", timeout=10.0)

    orchestrator = load_example().build_orchestrator(address)
    orchestrator.start()
    joiner = threading.Thread(target=orchestrator.join, daemon=True)
    joiner.start()
    try:
        for name in ("sensors", "valve"):
            wait_for(lambda: orchestrator.capability_broker.is_ready(name))
        yield send
    finally:
        orchestrator.shutdown()
        joiner.join(timeout=10)


def test_the_example_lists_both_capabilities(send):
    data = send("capabilities")["data"]

    listed = {
        (service["name"], spec["name"], spec["side_effects"])
        for service in data["services"]
        for spec in service["capabilities"]
    }
    assert listed == {("sensors", "moisture", False), ("valve", "open", True)}


def test_opening_the_valve_raises_the_moisture_the_sensors_report(send):
    before = send("invoke", ["sensors", "moisture"])["data"]["result"]["B"]

    opened = send("invoke", ["valve", "open", {"zone": "B", "seconds": 3}])
    assert opened["status"] == "success"
    assert opened["data"]["result"] == "Valve of zone B open for 3 s"

    wait_for(
        lambda: send("invoke", ["sensors", "moisture"])["data"]["result"]["B"]
        > before + 1.0
    )


def test_an_unknown_zone_is_an_error_from_the_agent(send):
    response = send("invoke", ["valve", "open", {"zone": "C", "seconds": 1}])

    assert response["status"] == "error"
    assert response["code"] == 500
    assert "Unknown zone 'C'" in response["error"]
