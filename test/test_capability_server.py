"""The agent side of capabilities: the per-generation queue and its server."""

import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec
from PyOrchestrate.core.agent import LoopingProcessAgent, LoopingThreadAgent
from PyOrchestrate.core.capabilities import capability, capability_request
from PyOrchestrate.core.orchestrator.memory import AgentEntry
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.event import AgentEvent
from PyOrchestrate.core.utilities.messaging import MessageChannel, ServiceMessage

RESULT = AgentEvent.CAPABILITY_RESULT.value


class Echo(LoopingThreadAgent):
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
        msg_channel=None,
        generation_id=0,
    ):
        super().__init__(
            name=name,
            config=config,
            plugin=plugin,
            control_events=control_events,
            state_events=state_events,
            msg_channel=msg_channel,
            generation_id=generation_id,
        )

    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)


def request(capability: str, args: dict, request_id: str = "r1", ttl: float = 5.0):
    return capability_request(request_id, capability, args, time.time() + ttl)


def wait_for(
    channel: MessageChannel,
    predicate: Callable[[ServiceMessage], bool],
    timeout: float = 5.0,
) -> Optional[ServiceMessage]:
    """Return the first message matching ``predicate``, or None at the timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = channel.receive(timeout=0.05)
        if msg is not None and predicate(msg):
            return msg
    return None


def is_result(msg: ServiceMessage) -> bool:
    return msg.payload.get("event") == RESULT


def collect(channel: MessageChannel, until_event: str, timeout: float = 5.0):
    """Collect every message up to and including the one with ``until_event``."""
    seen: list[ServiceMessage] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = channel.receive(timeout=0.05)
        if msg is None:
            continue
        seen.append(msg)
        if msg.payload.get("event") == until_event:
            return seen
    raise AssertionError(f"no '{until_event}' within {timeout} s: {seen}")


@pytest.fixture
def make_agent():
    agents: list[Echo] = []

    def make(**attributes: Any) -> Echo:
        agent = Echo(
            name="echo",
            msg_channel=MessageChannel("thread"),
            capability_channel=MessageChannel("thread"),
        )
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
    agent.capability_channel.send("", request("echo", {"zone": "B", "times": 2}))

    reply = wait_for(agent.msg_channel, is_result)

    assert reply is not None
    assert reply.type == "STATUS"
    assert reply.sender == "echo"
    assert reply.payload["status"] == "success"
    assert reply.payload["request_id"] == "r1"
    assert reply.payload["ok"] is True
    assert reply.payload["result"] == ["B", "B"]


def test_method_exception_becomes_error_and_agent_keeps_serving(make_agent):
    agent = started(make_agent())
    agent.capability_channel.send("", request("explode", {}, "r1"))
    agent.capability_channel.send("", request("echo", {"zone": "A"}, "r2"))

    failed = wait_for(agent.msg_channel, is_result)
    served = wait_for(agent.msg_channel, is_result)

    assert failed is not None and served is not None
    assert failed.payload["request_id"] == "r1"
    assert failed.payload["status"] == "error"
    assert failed.payload["ok"] is False
    assert failed.payload["error_type"] == "ValueError"
    assert failed.payload["error"] == "boom"
    assert served.payload["request_id"] == "r2"
    assert served.payload["ok"] is True
    assert served.payload["result"] == ["A"]
    assert agent.is_alive()


def test_unknown_capability_is_an_error(make_agent):
    agent = started(make_agent())
    agent.capability_channel.send("", request("missing", {}))

    reply = wait_for(agent.msg_channel, is_result)

    assert reply is not None
    assert reply.payload["ok"] is False
    assert reply.payload["error_type"] == "CapabilityError"
    assert "missing" in reply.payload["error"]


def test_non_json_result_is_an_error_naming_the_type(make_agent):
    agent = started(make_agent())
    agent.capability_channel.send("", request("stamp", {}))

    reply = wait_for(agent.msg_channel, is_result)

    assert reply is not None
    assert reply.payload["ok"] is False
    assert reply.payload["error_type"] == "CapabilityError"
    assert "datetime" in reply.payload["error"]


def test_expired_request_is_not_executed(make_agent):
    Echo.calls = 0
    agent = started(make_agent())
    agent.capability_channel.send("", request("bump", {}, ttl=-1))

    reply = wait_for(agent.msg_channel, is_result, timeout=0.5)

    assert reply is None
    assert Echo.calls == 0


def test_stop_waits_for_the_call_in_progress(make_agent):
    Echo.slow_started.clear()
    agent = started(make_agent())
    agent.capability_channel.send("", request("slow", {"seconds": 1.0}))
    assert Echo.slow_started.wait(timeout=5)

    agent.stop()
    agent.join(timeout=5)

    seen = collect(agent.msg_channel, AgentEvent.AGENT_CLOSE.value)
    results = [msg for msg in seen if is_result(msg)]
    assert len(results) == 1
    assert results[0].payload["ok"] is True
    assert results[0].payload["result"] == "done"


def test_requests_still_queued_at_stop_are_not_executed(make_agent):
    Echo.calls = 0
    Echo.slow_started.clear()
    agent = started(make_agent())
    agent.capability_channel.send("", request("slow", {"seconds": 0.5}, "r1"))
    agent.capability_channel.send("", request("bump", {}, "r2"))
    agent.capability_channel.send("", request("bump", {}, "r3"))
    assert Echo.slow_started.wait(timeout=5)

    agent.stop()
    agent.join(timeout=5)

    seen = collect(agent.msg_channel, AgentEvent.AGENT_CLOSE.value)
    answered = [msg.payload["request_id"] for msg in seen if is_result(msg)]
    assert answered == ["r1"]
    assert Echo.calls == 0


def test_server_starts_after_setup(make_agent):
    agent = make_agent(setup_delay=0.5)
    agent.start()
    agent.capability_channel.send("", request("ready", {}))

    reply = wait_for(agent.msg_channel, is_result)

    assert reply is not None
    assert reply.payload["ok"] is True
    assert reply.payload["result"] == "ready"


def test_server_is_listening_when_ready_is_sent(make_agent):
    agent = make_agent()
    agent.start()

    ready = wait_for(
        agent.msg_channel,
        lambda msg: msg.payload.get("event") == AgentEvent.AGENT_READY.value,
    )

    assert ready is not None
    names = {thread.name for thread in threading.enumerate()}
    assert "echo-capabilities" in names


def test_agent_without_capability_channel_serves_nothing():
    agent = Echo(name="no-channel", msg_channel=MessageChannel("thread"))
    agent.start()
    try:
        assert agent.state_events.ready_event.wait(timeout=5)
        names = {thread.name for thread in threading.enumerate()}
        assert "no-channel-capabilities" not in names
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
    assert entry.capability_channel is None


def test_each_generation_gets_a_fresh_queue():
    entry = AgentEntry(Echo, "echo", msg_channel=MessageChannel("thread"))

    entry._initialize_instance()
    first = entry.capability_channel
    entry._initialize_instance()
    second = entry.capability_channel

    assert first is not None and second is not None
    assert first is not second
    assert first.a_type == "thread"
    assert entry.instance.capability_channel is second


def test_a_process_generation_queue_is_discarded_on_the_next_one():
    entry = AgentEntry(
        ProcessEcho, "process-echo", msg_channel=MessageChannel("process")
    )

    entry._initialize_instance()
    first = entry.capability_channel
    assert first is not None and first.a_type == "process"
    first.send("", request("echo", {"zone": "never read"}))
    entry._initialize_instance()

    assert first.closed
    assert entry.capability_channel is not first
    entry.capability_channel.discard()


def test_orchestrated_agent_receives_its_generation_queue(orchestrator):
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("orchestrated", AgentTemplate(Echo), 1))
    entry = orchestrator.memory.get_agent("orchestrated")
    assert entry.state_events.ready_event.wait(timeout=5)

    assert entry.capability_channel is not None
    assert entry.capability_channel.a_type == "thread"
    assert entry.instance.capability_channel is entry.capability_channel
    names = {thread.name for thread in threading.enumerate()}
    assert "orchestrated-capabilities" in names


def test_agent_without_capabilities_gets_no_channel(orchestrator):
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("plain", AgentTemplate(Plain), 1))
    entry = orchestrator.memory.get_agent("plain")
    assert entry.state_events.ready_event.wait(timeout=5)

    assert entry.capabilities == {}
    assert entry.capability_channel is None
    assert entry.instance.capability_channel is None
    names = {thread.name for thread in threading.enumerate()}
    assert "plain-capabilities" not in names


def test_agent_with_explicit_init_without_kwargs_still_starts(orchestrator):
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("explicit", AgentTemplate(ExplicitInit), 1))
    entry = orchestrator.memory.get_agent("explicit")

    assert entry.state_events.ready_event.wait(timeout=5)
    assert entry.is_alive()


def test_process_agent_serves_a_capability():
    msg_channel = MessageChannel("process")
    capability_channel = MessageChannel("process")
    agent = ProcessEcho(
        name="process-echo",
        msg_channel=msg_channel,
        capability_channel=capability_channel,
    )
    agent.start()
    try:
        capability_channel.send("", request("echo", {"zone": "P", "times": 3}))

        reply = wait_for(msg_channel, is_result, timeout=15)

        assert reply is not None
        assert reply.payload["ok"] is True
        assert reply.payload["result"] == ["P", "P", "P"]
    finally:
        agent.stop()
        agent.join(timeout=10)
        if agent.is_alive():
            agent.terminate()
            agent.join(timeout=5)
        capability_channel.discard()
        msg_channel.close()


def test_discard_does_not_block_on_unread_requests():
    channel = MessageChannel("process")
    for index in range(50):
        channel.send("", request("echo", {"zone": "x" * 2000}, str(index)))

    channel.discard()
    channel.discard()

    assert channel.closed
