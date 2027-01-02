"""ZeroMQ plugins in agents started by apply().

The plugins are exercised on their own in test_communication_plugin.py. Here
they take the path a user's agent takes: the orchestrator copies, compares and,
for process agents, pickles them before the agent starts.
"""

import threading
import time

import pytest
import zmq

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.plugins import (
    PluginProtocol,
    SocketType,
    ZeroMQPair,
    ZeroMQPoller,
    ZeroMQPubSub,
    ZeroMQPushPull,
    ZeroMQReqRep,
    ZeroMQRouterDealer,
)
from test.submitting import free_address

_MESSAGES = 50
_MESSAGE_SIZE = 1_000_000

# The contexts seen by agents that run in this process.
_SEEN: list[zmq.Context] = []


def run_job(agent_class, plugin=None) -> OutcomeKind:
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    try:
        engine.apply(JobSpec("j", AgentTemplate(agent_class, plugin=plugin)))
        engine.join()
    finally:
        engine.shutdown()
    return engine.workload("j").result


def required(plugin):
    """An optional plugin that fails to start would still let the Job succeed."""
    plugin.required = True
    return plugin


_PLUGINS = {
    "pub": lambda: ZeroMQPubSub(free_address(), SocketType.PUB),
    "sub": lambda: ZeroMQPubSub(free_address(), SocketType.SUB),
    "req": lambda: ZeroMQReqRep(free_address(), SocketType.REQ),
    "rep": lambda: ZeroMQReqRep(free_address(), SocketType.REP),
    "push": lambda: ZeroMQPushPull(free_address(), SocketType.PUSH),
    "pull": lambda: ZeroMQPushPull(free_address(), SocketType.PULL),
    "router": lambda: ZeroMQRouterDealer(free_address(), SocketType.ROUTER),
    "dealer": lambda: ZeroMQRouterDealer(free_address(), SocketType.DEALER),
    "pair": lambda: ZeroMQPair(free_address()),
    "poller": lambda: ZeroMQPoller(),
}


class ThreadUser(BaseThreadAgent):
    class Plugin(BaseThreadAgent.Plugin):
        p: PluginProtocol

    plugin: Plugin

    def execute(self):
        super().execute()


class ProcessUser(BaseProcessAgent):
    class Plugin(BaseProcessAgent.Plugin):
        p: PluginProtocol

    plugin: Plugin

    def execute(self):
        super().execute()


class RequiredPush(ZeroMQPushPull):
    required = True


class DeclaredThread(BaseThreadAgent):
    class Plugin(BaseThreadAgent.Plugin):
        out = RequiredPush("tcp://127.0.0.1:*", SocketType.PUSH)

    plugin: Plugin

    def execute(self):
        super().execute()
        assert not self.plugin.out.socket.closed


class DeclaredProcess(BaseProcessAgent):
    class Plugin(BaseProcessAgent.Plugin):
        out = RequiredPush("tcp://127.0.0.1:*", SocketType.PUSH)

    plugin: Plugin

    def execute(self):
        super().execute()
        assert not self.plugin.out.socket.closed


class Sender(BaseProcessAgent):
    """Queues more than the peer has read, and returns at once."""

    class Plugin(BaseProcessAgent.Plugin):
        out: ZeroMQPushPull

    plugin: Plugin

    def setup(self):
        super().setup()
        self.plugin.out.setsockopt(zmq.LINGER, 10_000)

    def execute(self):
        super().execute()
        for _ in range(_MESSAGES):
            self.plugin.out.send(bytes(_MESSAGE_SIZE))


class TakenPortUser(BaseThreadAgent):
    class Plugin(BaseThreadAgent.Plugin):
        p: ZeroMQPushPull

    plugin: Plugin

    def validate_config(self):
        super().validate_config()
        _SEEN.append(self.plugin.p.context)  # Runs before the plugins start.

    def execute(self):
        super().execute()


@pytest.mark.parametrize("flavour", [ThreadUser, ProcessUser])
@pytest.mark.parametrize("name", _PLUGINS)
def test_a_plugin_given_to_the_spec_runs(flavour, name):
    plugin = required(_PLUGINS[name]())

    assert run_job(flavour, flavour.Plugin(p=plugin)) is OutcomeKind.SUCCEEDED


@pytest.mark.parametrize("agent_class", [DeclaredThread, DeclaredProcess])
def test_a_plugin_declared_on_the_class_runs(agent_class):
    assert run_job(agent_class) is OutcomeKind.SUCCEEDED


def test_messages_queued_by_a_process_agent_arrive():
    address = free_address()
    received = []

    def read_late():
        context = zmq.Context()
        # With its default limit. With a limit of one message, plain ZeroMQ loses some on
        # macOS when the other side closes, whatever the plugin does.
        pull = context.socket(zmq.PULL)
        pull.rcvtimeo = 8_000
        pull.connect(address)  # The plugin's PUSH socket is the side that binds.
        time.sleep(1.5)
        try:
            while len(received) < _MESSAGES:
                pull.recv()
                received.append(1)
        except zmq.Again:
            pass
        pull.close(linger=0)
        context.term()

    reader = threading.Thread(target=read_late)
    reader.start()
    plugin = required(ZeroMQPushPull(address, SocketType.PUSH))

    result = run_job(Sender, Sender.Plugin(out=plugin))
    reader.join(timeout=30)

    assert result is OutcomeKind.SUCCEEDED
    assert len(received) == _MESSAGES


@pytest.mark.parametrize("is_required", [False, True])
def test_a_taken_port_leaves_no_context_open(is_required):
    address = free_address()
    holder = zmq.Context()
    taken = holder.socket(zmq.PUSH)
    taken.bind(address)
    plugin = ZeroMQPushPull(address, SocketType.PUSH)
    plugin.required = is_required
    _SEEN.clear()

    try:
        result = run_job(TakenPortUser, TakenPortUser.Plugin(p=plugin))
    finally:
        taken.close(linger=0)
        holder.term()

    expected = OutcomeKind.FAILED if is_required else OutcomeKind.SUCCEEDED
    assert result is expected
    assert _SEEN[-1].closed


def test_an_initialized_plugin_cannot_go_in_a_spec():
    plugin = ZeroMQPair(free_address())
    plugin.initialize()

    try:
        with pytest.raises(ValueError, match="already initialized"):
            run_job(ThreadUser, ThreadUser.Plugin(p=plugin))
    finally:
        plugin.finalize()


@pytest.mark.parametrize(
    "make",
    [
        lambda context: ZeroMQPushPull(
            free_address(), SocketType.PUSH, context=context
        ),
        lambda context: ZeroMQPoller(context=context),
    ],
    ids=["socket", "poller"],
)
def test_a_context_of_the_caller_cannot_go_in_a_spec(make):
    context = zmq.Context()

    try:
        with pytest.raises(ValueError, match="context="):
            run_job(ThreadUser, ThreadUser.Plugin(p=make(context)))
    finally:
        context.term()
