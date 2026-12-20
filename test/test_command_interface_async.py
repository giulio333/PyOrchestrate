"""`invoke` is answered asynchronously by the command interface."""

import subprocess
import sys
import textwrap
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from PyOrchestrate.client import OrchestratorUnavailable, request
from PyOrchestrate import AgentTemplate, DeploymentSpec
from PyOrchestrate.core.agent import LoopingThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.messaging import MessageChannel, ServiceMessage

PORTS = iter(range(5720, 5730))

# Tags of the `act` calls the agent executed, in order.
ACTED: list[str] = []


class Slow(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Sleep, then answer.", timeout=30.0)
    def wait(self, seconds: float) -> str:
        time.sleep(seconds)
        return "done"

    @capability(description="Record a tag.", side_effects=True, timeout=1.0)
    def act(self, tag: str) -> str:
        ACTED.append(tag)
        return tag


class Sensors(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Current readings by zone.")
    def current(self) -> dict[str, float]:
        return {"A": 41.0, "B": 18.0}


def wait_for(condition: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.02)


@contextmanager
def serving(**config: Any) -> Iterator[tuple[Orchestrator, str]]:
    """A DAEMON orchestrator with its command interface on a port of its own."""
    address = f"tcp://127.0.0.1:{next(PORTS)}"
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
            check_interval=0.1,
            **config,
        ),
        name="async_commands_orchestrator",
    )
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("slow", AgentTemplate(Slow), 1))
    orchestrator.apply(DeploymentSpec("sensors", AgentTemplate(Sensors), 1))
    joiner = threading.Thread(target=orchestrator.join, daemon=True)
    joiner.start()
    try:
        for name in ("slow", "sensors"):
            wait_for(lambda: orchestrator.capability_broker.is_ready(name))
        yield orchestrator, address
    finally:
        orchestrator.shutdown()
        joiner.join(timeout=10)


def send(address: str, command: str, args: list | None = None) -> dict:
    return request(address, command, args, sender="test", timeout=10.0)


class Call:
    """Runs one request in a thread and keeps its outcome."""

    def __init__(self, address: str, command: str, args: list, timeout: float = 10.0):
        self.response: dict[str, Any] | None = None
        self.error: Exception | None = None
        self.finished_at: float | None = None
        self._thread = threading.Thread(
            target=self._run, args=(address, command, args, timeout), daemon=True
        )
        self._thread.start()

    def _run(self, address: str, command: str, args: list, timeout: float) -> None:
        try:
            self.response = request(
                address, command, args, sender="test", timeout=timeout
            )
        except Exception as error:
            self.error = error
        self.finished_at = time.monotonic()

    def join(self, timeout: float) -> None:
        self._thread.join(timeout=timeout)
        assert not self._thread.is_alive(), "the request did not return in time"


@pytest.fixture
def orch() -> Iterator[str]:
    with serving() as (_, address):
        yield address


def test_ps_answers_while_a_slow_invoke_runs(orch):
    slow = Call(orch, "invoke", ["slow", "wait", {"seconds": 2}])
    time.sleep(0.2)

    started = time.monotonic()
    response = send(orch, "ps")
    elapsed = time.monotonic() - started

    assert response["status"] == "success"
    assert elapsed < 0.5
    slow.join(timeout=10)
    assert slow.response is not None
    assert slow.response["data"]["result"] == "done"


def test_stop_of_the_busy_agent_is_accepted_during_its_call(orch):
    slow = Call(orch, "invoke", ["slow", "wait", {"seconds": 2}])
    time.sleep(0.2)

    started = time.monotonic()
    response = send(orch, "scale_workload", ["slow", 0])
    elapsed = time.monotonic() - started

    assert response["status"] == "success"
    assert elapsed < 1.0
    # The stop waits for the call in progress, which still gets its answer.
    slow.join(timeout=10)
    assert slow.response is not None
    assert slow.response["status"] == "success"
    assert slow.response["data"]["result"] == "done"


def test_concurrent_invokes_get_their_own_answers(orch):
    slow = Call(orch, "invoke", ["slow", "wait", {"seconds": 1}])
    time.sleep(0.2)
    fast = Call(orch, "invoke", ["sensors", "current"])

    slow.join(timeout=10)
    fast.join(timeout=10)

    assert slow.response is not None and fast.response is not None
    assert slow.response["data"] == {
        "agent": "slow",
        "capability": "wait",
        "result": "done",
    }
    assert fast.response["data"] == {
        "agent": "sensors",
        "capability": "current",
        "result": {"A": 41.0, "B": 18.0},
    }
    assert fast.finished_at is not None and slow.finished_at is not None
    assert fast.finished_at < slow.finished_at


def test_a_call_that_waited_for_a_worker_past_its_deadline_never_starts():
    ACTED.clear()
    with serving(command_invoke_workers=1) as (orchestrator, address):
        # The only worker is held for 1.5 s.
        busy = Call(address, "invoke", ["slow", "wait", {"seconds": 1.5}])
        time.sleep(0.2)
        # Queued behind it: one with a 0.3 s budget, one with the 1 s
        # timeout of `act`. Both expire while waiting for the worker.
        budget = Call(address, "invoke", ["slow", "act", {"tag": "budget"}, 0.3])
        own_timeout = Call(address, "invoke", ["slow", "act", {"tag": "own"}])

        for call in (busy, budget, own_timeout):
            call.join(timeout=10)
        # Time for a request that reached the agent's queue to be executed.
        time.sleep(0.5)

        assert busy.response is not None
        assert busy.response["status"] == "success"
        for call in (budget, own_timeout):
            assert call.response is not None
            assert call.response["code"] == 504
            assert "before it was sent" in call.response["error"]
        assert ACTED == []
        events = orchestrator.event_bus.event_store.last(
            n=10, agent="slow", event_name="CAPABILITY_INVOKED"
        )
        assert sorted(event.data["outcome"] for event in events) == [
            "504",
            "504",
            "ok",
        ]

        # With the worker free, the same call runs.
        after = send(address, "invoke", ["slow", "act", {"tag": "after"}, 5])
        assert after["data"]["result"] == "after"
        assert ACTED == ["after"]


SHUTDOWN_SCRIPT = """
import time

from PyOrchestrate import AgentTemplate, DeploymentSpec

from PyOrchestrate.core.agent import LoopingProcessAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode


class Slow(LoopingProcessAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Sleep, then answer.", timeout=120.0)
    def wait(self, seconds: float) -> str:
        time.sleep(seconds)
        return "done"


if __name__ == "__main__":
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address="{address}",
            check_interval=0.1,
            agent_stop_timeout=2.0,
        ),
        name="shutdown_orchestrator",
    )
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("slow", AgentTemplate(Slow), 1))
    orchestrator.join()
"""


def _ready(address: str) -> bool:
    try:
        response = request(address, "capabilities", sender="test", timeout=1.0)
    except OrchestratorUnavailable:
        return False
    agents = response.get("data", {}).get("agents", [])
    return any(agent["name"] == "slow" and agent["ready"] for agent in agents)


def test_shutdown_with_an_invoke_in_flight_does_not_hang(tmp_path: Path):
    address = f"tcp://127.0.0.1:{next(PORTS)}"
    script = tmp_path / "orchestrator_script.py"
    script.write_text(textwrap.dedent(SHUTDOWN_SCRIPT).replace("{address}", address))
    process = subprocess.Popen(
        [sys.executable, str(script)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for(lambda: _ready(address), timeout=30.0)
        slow = Call(address, "invoke", ["slow", "wait", {"seconds": 60}], timeout=30.0)
        time.sleep(0.5)

        assert send(address, "shutdown")["status"] == "success"

        process.wait(timeout=10)
        slow.join(timeout=35)
        if slow.error is not None:
            assert isinstance(slow.error, OrchestratorUnavailable)
        else:
            assert slow.response is not None
            assert slow.response["status"] == "error"
            # 502 when the agent, terminated by the shutdown, ends the call
            # first; 503 when the broker closes with the call still waiting.
            assert slow.response["code"] in (502, 503)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def test_send_to_rejects_non_router_channel():
    channel = MessageChannel("thread")
    msg = ServiceMessage.create_command_response(sender="test", status="success")

    with pytest.raises(ValueError):
        channel.send_to(b"client", msg)
    assert channel.last_identity is None
