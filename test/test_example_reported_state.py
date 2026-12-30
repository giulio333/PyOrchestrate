"""
Runs examples/single_file/agents/example_reported_state.py and reads the states the
way its docstring tells a reader to: over the command interface.
"""

import importlib.util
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
    / "agents"
    / "example_reported_state.py"
)


def load_example() -> ModuleType:
    spec = importlib.util.spec_from_file_location("example_reported_state", EXAMPLE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wait_for(condition: Callable[[], bool], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.05)


@pytest.fixture
def reported(address):
    """Run the example, and return what reads the states of a workload."""

    def reported(workload: str) -> list[dict[str, Any]]:
        command = ("reported_state", [workload])
        answer = request(address, *command, sender="test", timeout=10.0)
        assert answer["status"] == "success", answer
        return answer["data"]["replicas"]

    orchestrator = load_example().build_orchestrator(address)
    try:
        yield reported
    finally:
        orchestrator.shutdown()


def test_every_replica_shows_its_own_queue(reported):
    wait_for(lambda: len(reported("processor")) == 3)

    for state in reported("processor"):
        assert set(state["values"]) == {"pending", "processed", "phase"}
        assert not state["ended"]


def test_the_import_that_failed_tells_how_far_it_got(reported):
    wait_for(lambda: any(state["ended"] for state in reported("import-orders")))

    (state,) = reported("import-orders")
    assert state["values"] == {"file": "orders.csv", "rows": 3000}
