"""The agent side of capabilities: the line of each attempt and its server."""

import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional, TypeVar
from uuid import uuid4

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec
from PyOrchestrate.core.agent import LoopingProcessAgent, LoopingThreadAgent
from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.messages import (
    AgentClosing,
    AgentReady,
    CallError,
    CapabilityCall,
    CapabilityResult,
)
from PyOrchestrate.core.orchestrator.memory import AgentEntry
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.agent_line import (
    AgentHub,
    ProcessLink,
    ThreadLink,
)
from PyOrchestrate.core.utilities.messaging import MessageChannel, ServiceMessage

Message = TypeVar("Message")


class Line:
    """The line of an agent started by hand, on the side of the orchestrator."""

    def __init__(self, process: bool) -> None:
        self.hub = AgentHub()
        self.key = AttemptKey(uuid4(), 1)
        self.link = self.hub.open(self.key, process)

    def tell(self, call: CapabilityCall) -> None:
        self.hub.tell(self.key, call)

    def receive(self, timeout: float) -> object:
        received = self.hub.receive(timeout)
        return None if received is None else received[1]


class Echo(LoopingThreadAgent):
    line: Line
    calls = 0
    slow_started = threading.Event()

    def setup(self) -> None:
        super().setup()
        self.ready_value: Optional[str] = None
        time.sleep(getattr(self, "setup_delay", 0.0))
        self.ready_value = "ready"

    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Echo a zone.")
    def echo(self, zone: str, times: int = 1) -> list[str]:
        return [zone] * times

    @capability(description="Always fails.")
    def explode(self) -> str:
        raise ValueError("boom")

    @capability(description="Return something JSON cannot carry.")
    def stamp(self) -> dict:
        return {"t": datetime.now()}

    @capability(description="Count the calls.", side_effects=True)
    def bump(self) -> int:
        type(self).calls += 1
        return type(self).calls

    @capability(description="Sleep, then answer.")
    def slow(self, seconds: float) -> str:
        type(self).slow_started.set()
        time.sleep(seconds)
        return "done"

    @capability(description="Return what setup() prepared.")
    def ready(self) -> Optional[str]:
        return self.ready_value


class ProcessEcho(LoopingProcessAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Echo a zone.")
    def echo(self, zone: str, times: int = 1) -> list[str]:
        return [zone] * times


class _AnyTyped(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()

    @capability(description="Not describable.")
    def bad(self, value: Any) -> str:
        return ""


class Plain(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)


class ExplicitInit(LoopingThreadAgent):
    def __init__(
        self,
        name=None,
        config=None,
        plugin=None,
        control_events=None,
        state_events=None,
        link=None,
        generation_id=0,
    ):
        super().__init__(
            name=name,
            config=config,
            plugin=plugin,
            control_events=control_events,
            state_events=state_events,
            link=link,
            generation_id=generation_id,
        )

    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)


def request(capability: str, args: dict, request_id: str = "r1", ttl: float = 5.0):
    return CapabilityCall(request_id, capability, args, time.time() + ttl)


def wait_for(line: Line, kind: type[Message], timeout: float = 5.0) -> Message:
    """Return the first message of a class."""
    return collect(line, kind, timeout)[-1]


def wait_until(condition: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def collect(line: Line, until: type, timeout: float = 5.0) -> list[Any]:
    """Collect every message up to and including the first one of a class."""
    seen: list[object] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = line.receive(timeout=0.05)
        if msg is None:
            continue
        seen.append(msg)
        if type(msg) is until:
            return seen
    raise AssertionError(f"no {until.__name__} within {timeout} s: {seen}")


@pytest.fixture
def make_agent():
    agents: list[Echo] = []

    def make(**attributes: Any) -> Echo:
        line = Line(process=False)
        agent = Echo(name="echo", link=line.link)
        agent.line = line
        for key, value in attributes.items():
            setattr(agent, key, value)
        agents.append(agent)
        return agent

    yield make
    for agent in agents:
        agent.stop()
        agent.join(timeout=5)


def started(agent: Echo) -> Echo:
    agent.start()
    assert agent.state_events.ready_event.wait(timeout=5)
    return agent


def test_answers_a_request_with_the_encoded_result(make_agent):
    agent = started(make_agent())
    agent.line.tell(request("echo", {"zone": "B", "times": 2}))

    assert wait_for(agent.line, CapabilityResult) == CapabilityResult("r1", ["B", "B"])


def test_method_exception_becomes_error_and_agent_keeps_serving(make_agent):
    agent = started(make_agent())
    agent.line.tell(request("explode", {}, "r1"))
    agent.line.tell(request("echo", {"zone": "A"}, "r2"))

    failed = wait_for(agent.line, CapabilityResult)
    served = wait_for(agent.line, CapabilityResult)

    error = CallError(500, "ValueError: boom")
    assert failed == CapabilityResult("r1", error=error)
    assert served == CapabilityResult("r2", ["A"])
    assert agent.is_alive()


def test_unknown_capability_is_an_error(make_agent):
    agent = started(make_agent())
    agent.line.tell(request("missing", {}))

    reply = wait_for(agent.line, CapabilityResult)

    error = CallError(500, "CapabilityError: Unknown capability 'missing'")
    assert reply == CapabilityResult("r1", error=error)


def test_non_json_result_is_an_error_naming_the_type(make_agent):
    agent = started(make_agent())
    agent.line.tell(request("stamp", {}))

    error = wait_for(agent.line, CapabilityResult).error

    assert error is not None
    assert error.text.startswith("CapabilityError: ") and "datetime" in error.text


def test_expired_request_is_not_executed(make_agent):
    Echo.calls = 0
    agent = started(make_agent())
    agent.line.tell(request("bump", {}, ttl=-1))

    reply = wait_for(agent.line, CapabilityResult)

    assert reply == CapabilityResult("r1", expired=True)
    assert Echo.calls == 0


def test_stop_waits_for_the_call_in_progress(make_agent):
    Echo.slow_started.clear()
    agent = started(make_agent())
    agent.line.tell(request("slow", {"seconds": 1.0}))
    assert Echo.slow_started.wait(timeout=5)

    agent.stop()
    agent.join(timeout=5)

    seen = collect(agent.line, AgentClosing)
    results = [msg for msg in seen if isinstance(msg, CapabilityResult)]
    assert results == [CapabilityResult("r1", "done")]


def test_requests_still_queued_at_stop_are_not_executed(make_agent):
    Echo.calls = 0
    Echo.slow_started.clear()
    agent = started(make_agent())
    agent.line.tell(request("slow", {"seconds": 0.5}, "r1"))
    agent.line.tell(request("bump", {}, "r2"))
    agent.line.tell(request("bump", {}, "r3"))
    assert Echo.slow_started.wait(timeout=5)

    agent.stop()
    agent.join(timeout=5)

    seen = collect(agent.line, AgentClosing)
    results = [msg for msg in seen if isinstance(msg, CapabilityResult)]
    assert [answer.request_id for answer in results] == ["r1"]
    assert Echo.calls == 0


def test_server_starts_after_setup(make_agent):
    agent = make_agent(setup_delay=0.5)
    agent.start()
    agent.line.tell(request("ready", {}))

    assert wait_for(agent.line, CapabilityResult).result == "ready"


def test_server_is_listening_when_ready_is_sent(make_agent):
    agent = make_agent()
    agent.start()

    wait_for(agent.line, AgentReady)

    names = {thread.name for thread in threading.enumerate()}
    assert "echo-capabilities" in names


def test_agent_without_an_orchestrator_serves_nothing():
    agent = Echo(name="alone")
    agent.start()
    try:
        assert agent.state_events.ready_event.wait(timeout=5)
        names = {thread.name for thread in threading.enumerate()}
        assert "alone-capabilities" not in names
    finally:
        agent.stop()
        agent.join(timeout=5)


@pytest.fixture
def orchestrator():
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=False,
            check_interval=0.05,
            agent_stop_timeout=3.0,
        ),
        name="capability_orchestrator",
    )
    yield result
    result.stop()
    result.shutdown()


def test_register_agent_rejects_a_bad_declaration(orchestrator):
    with pytest.raises(TypeError) as caught:
        orchestrator.lifecycle_manager.register_agent(_AnyTyped, "x")

    assert "_AnyTyped.bad" in str(caught.value)


def test_entry_exposes_the_capabilities_of_its_class(orchestrator):
    entry = orchestrator.lifecycle_manager.register_agent(Echo, "echo")

    assert set(entry.capabilities) == {
        "echo",
        "explode",
        "stamp",
        "bump",
        "slow",
        "ready",
    }


def ready_agent(orchestrator: Orchestrator, but: list[AttemptKey]) -> AgentEntry:
    """Return the agent of the workload "orchestrated", once it is a new attempt."""

    def ready() -> list[AgentEntry]:
        return [
            entry
            for entry in orchestrator.memory.agents
            if orchestrator.capability_broker.is_ready(entry.name)
            and entry.current_attempt_key not in but
        ]

    wait_until(ready)
    return ready()[0]


@pytest.mark.parametrize(
    "agent, link", [(Echo, ThreadLink), (ProcessEcho, ProcessLink)]
)
def test_each_attempt_gets_a_line_of_its_own(orchestrator, agent, link):
    orchestrator.start()
    hub = orchestrator.msg_channel
    keys: list[AttemptKey] = []
    for _ in range(2):
        orchestrator.apply(DeploymentSpec("orchestrated", AgentTemplate(agent), 1))
        entry = ready_agent(orchestrator, keys)
        key = entry.current_attempt_key
        hub.tell(key, request("echo", {"zone": "A"}))
        assert type(entry.instance._pyorchestrate_link) is link

        orchestrator.scale("orchestrated", 0)
        wait_until(lambda: not orchestrator.memory.agents)

        with pytest.raises(ValueError):
            hub.tell(key, request("echo", {"zone": "too late"}))
        keys.append(key)

    assert keys[0] != keys[1]
    assert not hub._lines and not hub._threads


def test_requests_left_by_an_attempt_never_reach_the_next_one(orchestrator):
    Echo.calls = 0
    Echo.slow_started.clear()
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("orchestrated", AgentTemplate(Echo), 1))
    key = ready_agent(orchestrator, []).current_attempt_key
    for left in (request("slow", {"seconds": 0.5}), request("bump", {}, "r2")):
        orchestrator.msg_channel.tell(key, left)
    assert Echo.slow_started.wait(timeout=5)

    orchestrator.scale("orchestrated", 0)
    orchestrator.scale("orchestrated", 1)
    ready_agent(orchestrator, [key])
    wait_until(lambda: len(orchestrator.memory.agents) == 1)
    time.sleep(0.2)

    assert Echo.calls == 0


def test_orchestrated_agent_with_capabilities_serves_them(orchestrator):
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("orchestrated", AgentTemplate(Echo), 1))
    entry = orchestrator.memory.get_agent("orchestrated")
    assert entry.state_events.ready_event.wait(timeout=5)

    names = {thread.name for thread in threading.enumerate()}
    assert "orchestrated-capabilities" in names


def test_agent_without_capabilities_starts_no_thread_for_them(orchestrator):
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("plain", AgentTemplate(Plain), 1))
    entry = orchestrator.memory.get_agent("plain")
    assert entry.state_events.ready_event.wait(timeout=5)

    assert entry.capabilities == {}
    names = {thread.name for thread in threading.enumerate()}
    assert "plain-capabilities" not in names


def test_agent_with_explicit_init_without_kwargs_still_starts(orchestrator):
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("explicit", AgentTemplate(ExplicitInit), 1))
    entry = orchestrator.memory.get_agent("explicit")

    assert entry.state_events.ready_event.wait(timeout=5)
    assert entry.is_alive()


def test_process_agent_serves_a_capability():
    line = Line(process=True)
    agent = ProcessEcho(name="process-echo", link=line.link)
    agent.start()
    try:
        line.tell(request("echo", {"zone": "P", "times": 3}))

        reply = wait_for(line, CapabilityResult, timeout=15)

        assert reply == CapabilityResult("r1", ["P", "P", "P"])
    finally:
        agent.stop()
        agent.join(timeout=10)
        if agent.is_alive():
            agent.terminate()
            agent.join(timeout=5)
        line.hub.close()


def test_discard_does_not_block_on_unread_requests():
    channel = MessageChannel("process")
    for index in range(50):
        request_id, text = str(index), "x" * 2000
        channel.send("", ServiceMessage.create_command("a", "b", [text], request_id))

    channel.discard()
    channel.discard()

    assert channel.closed
