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
from PyOrchestrate import AgentTemplate, DeploymentSpec, ServiceSpec
from PyOrchestrate.core.agent import LoopingThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator import command_interface
from PyOrchestrate.core.orchestrator.channel_handler import ChannelHandler
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.messaging import CommandConnection, ServiceMessage
from test.submitting import free_address

pytestmark = pytest.mark.slow

# Tags of the `act` calls the agent executed, in order.
ACTED: list[str] = []
# Set by a `wait` call when the agent starts it.
WAITING = threading.Event()


class Slow(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Sleep, then answer.", timeout=30.0)
    def wait(self, seconds: float) -> str:
        WAITING.set()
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
    address = free_address()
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
    for name in ("slow", "sensors"):
        orchestrator.apply_service(ServiceSpec(name, name))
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


def keep_busy(address: str, seconds: float) -> Call:
    """Call `wait` on the agent `slow`, and return once the agent has started it."""
    WAITING.clear()
    call = Call(address, "invoke", ["slow", "wait", {"seconds": seconds}])
    assert WAITING.wait(10), "the call never started"
    return call


@pytest.fixture
def orch() -> Iterator[str]:
    with serving() as (_, address):
        yield address


def test_ps_answers_while_a_slow_invoke_runs(orch):
    slow = keep_busy(orch, 2)

    started = time.monotonic()
    response = send(orch, "ps")
    elapsed = time.monotonic() - started

    assert response["status"] == "success"
    assert elapsed < 1.5  # The call takes 2.
    slow.join(timeout=10)
    assert slow.response is not None
    assert slow.response["data"]["result"] == "done"


def test_an_answer_does_not_wait_for_the_next_poll(monkeypatch):
    """The outcome wakes the socket thread, which used to look every 50 ms."""

    def slow_poll(**options: Any) -> ChannelHandler:
        return ChannelHandler(**{**options, "poll_timeout": 1.5})

    monkeypatch.setattr(command_interface, "ChannelHandler", slow_poll)
    with serving() as (_, address):
        started = time.monotonic()
        response = send(address, "invoke", ["sensors", "current", {}])
        elapsed = time.monotonic() - started

    assert response["status"] == "success", response
    assert elapsed < 1.0


def test_stop_of_the_busy_agent_is_accepted_during_its_call(orch):
    slow = keep_busy(orch, 2)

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
    slow = keep_busy(orch, 1)
    fast = Call(orch, "invoke", ["sensors", "current"])

    slow.join(timeout=10)
    fast.join(timeout=10)

    assert slow.response is not None and fast.response is not None
    assert slow.response["data"] == {
        "service": "slow",
        "replica": "slow",
        "capability": "wait",
        "result": "done",
    }
    assert fast.response["data"] == {
        "service": "sensors",
        "replica": "sensors",
        "capability": "current",
        "result": {"A": 41.0, "B": 18.0},
    }
    assert fast.finished_at is not None and slow.finished_at is not None
    assert fast.finished_at < slow.finished_at


@pytest.mark.parametrize(
    "args, status",
    [
        (["sensors", "current", {}], "success"),
        (["sensors", "no_such_capability", {}], "error"),
        # Refused before a call starts.
        (["sensors"], "error"),
    ],
)
def test_the_answer_to_an_invoke_names_its_request(orch, args, status):
    message = ServiceMessage.create_command("test", "invoke", args)
    connection = CommandConnection(orch)
    try:
        answer = connection.send_and_receive(message, timeout=10.0)
    finally:
        connection.close()

    assert answer is not None
    assert answer.payload["status"] == status, answer.payload
    assert answer.payload["request_id"] == message.payload["request_id"]


def test_a_call_that_expires_in_line_never_starts():
    ACTED.clear()
    with serving() as (orchestrator, address):
        busy = keep_busy(address, 2.5)
        # One with a budget of 0.3 s, one with the timeout of `act`, a second.
        budget = Call(address, "invoke", ["slow", "act", {"tag": "budget"}, 0.3])
        own_timeout = Call(address, "invoke", ["slow", "act", {"tag": "own"}])

        for call in (busy, budget, own_timeout):
            call.join(timeout=10)
        time.sleep(0.5)

        assert busy.response is not None
        assert busy.response["status"] == "success"
        for call in (budget, own_timeout):
            assert call.response is not None
            assert call.response["code"] == 504
        assert ACTED == []
        events = orchestrator.event_bus.event_store.last(
            n=10, event_name="CAPABILITY_INVOKED"
        )
        assert [event.data["outcome"] for event in events] == ["504", "504", "ok"]

        after = send(address, "invoke", ["slow", "act", {"tag": "after"}, 5])
        assert after["data"]["result"] == "after"
        assert ACTED == ["after"]


def test_a_full_line_holds_up_nothing_else():
    with serving(service_max_pending=16) as (orchestrator, address):
        broker = orchestrator.capability_broker
        # The first one holds the replica while the others get in line.
        line = [Call(address, "invoke", ["slow", "wait", {"seconds": 3.0}], 20.0)]
        wait_for(lambda: len(broker._pending) == 1)
        line += [
            Call(address, "invoke", ["slow", "wait", {"seconds": 0.0}], timeout=20.0)
            for _ in range(15)
        ]
        wait_for(lambda: len(broker._queued) == 15)

        started = time.monotonic()
        refused = send(address, "invoke", ["slow", "wait", {"seconds": 0.0}])
        assert refused["code"] == 429
        assert send(address, "ps")["status"] == "success"
        # The limit is of a client for one Service.
        assert send(address, "invoke", ["sensors", "current"])["status"] == "success"
        assert time.monotonic() - started < 1.0

        for call in line:
            call.join(timeout=15)
            assert call.response is not None
            assert call.response["status"] == "success"


def test_an_answer_that_fails_does_not_lose_the_others(monkeypatch):
    with serving(agent_stop_timeout=0.5) as (orchestrator, address):
        store, record = orchestrator.event_bus.event_store, []

        def broken(**event):
            if event["event_name"] == "CAPABILITY_INVOKED":
                record.append(event)
                raise RuntimeError("no room")

        calls = [Call(address, "invoke", ["slow", "wait", {"seconds": 3.0}])]
        wait_for(lambda: len(orchestrator.capability_broker._pending) == 1)
        calls.append(Call(address, "invoke", ["slow", "wait", {"seconds": 0}, 9.0]))
        calls += [
            Call(address, "invoke", ["slow", "act", {"tag": "x"}, 9.0])
            for _ in range(3)
        ]
        wait_for(lambda: len(orchestrator.capability_broker._queued) == 4)
        monkeypatch.setattr(store, "record", broken)

        orchestrator.shutdown()

        for call in calls:
            call.join(timeout=5)
            assert call.response is not None, call.error
            assert call.response["code"] == 503
        assert len(record) == 5


def test_shutdown_answers_every_client():
    with serving(agent_stop_timeout=0.5) as (orchestrator, address):
        calls = [keep_busy(address, 3.0)]
        calls += [
            Call(address, "invoke", ["slow", "act", {"tag": "x"}, 9.0])
            for _ in range(5)
        ]
        wait_for(lambda: len(orchestrator.capability_broker._queued) == 5)

        orchestrator.shutdown()

        for call in calls:
            call.join(timeout=5)
            assert call.response is not None, call.error
            assert call.response["code"] == 503


SHUTDOWN_SCRIPT = """
import time

from PyOrchestrate import AgentTemplate, DeploymentSpec, ServiceSpec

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
    orchestrator.apply_service(ServiceSpec("slow", "slow"))
    orchestrator.apply(DeploymentSpec("slow", AgentTemplate(Slow), 1))
    orchestrator.join()
"""


def _ready(address: str) -> bool:
    try:
        response = request(address, "capabilities", sender="test", timeout=1.0)
    except OrchestratorUnavailable:
        return False
    services = response.get("data", {}).get("services", [])
    return any(item["ready"] for entry in services for item in entry["replicas"])


def test_shutdown_with_an_invoke_in_flight_does_not_hang(tmp_path: Path):
    address = free_address()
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
        assert slow.response is not None, slow.error
        # 502 when the agent, terminated by the shutdown, ends the call first;
        # 503 when the broker closes with the call still waiting.
        assert slow.response["code"] in (502, 503)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
