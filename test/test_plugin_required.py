"""`required=` and `available` on the plugins that open an external resource."""

import socket
import subprocess
import sys

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.plugins import (
    PluginProtocol,
    PostgreSQLPlugin,
    SocketType,
    ZeroMQPair,
    ZeroMQPubSub,
    ZeroMQPushPull,
    ZeroMQReqRep,
    ZeroMQRouterDealer,
)

# ZeroMQ has no such transport, so initialize() fails.
_REFUSED = "nope://x"
_UNSET = "PYORCHESTRATE_TEST_UNSET_DSN"

_PLUGINS = {
    "pubsub": lambda **kw: ZeroMQPubSub(_REFUSED, SocketType.PUB, **kw),
    "reqrep": lambda **kw: ZeroMQReqRep(_REFUSED, SocketType.REQ, **kw),
    "pushpull": lambda **kw: ZeroMQPushPull(_REFUSED, SocketType.PUSH, **kw),
    "routerdealer": lambda **kw: ZeroMQRouterDealer(_REFUSED, SocketType.DEALER, **kw),
    "pair": lambda **kw: ZeroMQPair(_REFUSED, **kw),
}

# `available` as seen by the agents of this process.
_SEEN: list[bool] = []


class RequiredPush(ZeroMQPushPull):
    required = True


class RequiredDatabase(PostgreSQLPlugin):
    required = True


class OwnFlag(ZeroMQPair):
    """A subclass written before `available` existed."""

    def __init__(self):
        super().__init__(_REFUSED)
        self.available = True

    def initialize(self):
        pass


class User(BaseThreadAgent):
    class Plugin(BaseThreadAgent.Plugin):
        p: PluginProtocol

    plugin: Plugin

    def execute(self):
        super().execute()
        _SEEN.append(getattr(self.plugin.p, "available"))


def run_job(plugin) -> OutcomeKind:
    _SEEN.clear()
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    try:
        template = AgentTemplate(User, plugin=User.Plugin(p=plugin))
        engine.apply(JobSpec("j", template))
        engine.join()
    finally:
        engine.shutdown()
    return engine.workload("j").result


def free_address() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"tcp://127.0.0.1:{probe.getsockname()[1]}"


@pytest.mark.parametrize("name", _PLUGINS)
def test_a_required_plugin_that_cannot_start_fails_the_job(name):
    assert run_job(_PLUGINS[name](required=True)) is OutcomeKind.FAILED
    assert _SEEN == []


@pytest.mark.parametrize("name", _PLUGINS)
def test_an_optional_plugin_that_cannot_start_is_not_available(name):
    assert run_job(_PLUGINS[name]()) is OutcomeKind.SUCCEEDED
    assert _SEEN == [False]


@pytest.mark.parametrize(
    "make",
    [
        lambda: RequiredPush(_REFUSED, SocketType.PUSH),
        lambda: RequiredDatabase(dsn_env=_UNSET),
    ],
)
def test_a_subclass_that_is_required_stays_required(make):
    plugin = make()

    assert plugin.required
    assert run_job(plugin) is OutcomeKind.FAILED


@pytest.mark.parametrize(
    "make",
    [
        lambda: RequiredPush(_REFUSED, SocketType.PUSH, required=False),
        lambda: RequiredDatabase(dsn_env=_UNSET, required=False),
    ],
)
def test_the_argument_wins_over_the_class(make):
    assert run_job(make()) is OutcomeKind.SUCCEEDED


@pytest.fixture
def pairs():
    """Plugins finalized even when a test fails: an open socket hangs the exit."""
    made: list[ZeroMQPair] = []

    def make(address):
        made.append(ZeroMQPair(address))
        return made[-1]

    yield make
    for plugin in made:
        plugin.finalize()


def test_available_follows_the_socket(pairs):
    plugin = pairs(free_address())
    assert not plugin.available

    plugin.initialize()
    assert plugin.available

    plugin.finalize()
    assert not plugin.available


def test_a_start_that_failed_is_not_available(pairs):
    plugin = pairs(_REFUSED)
    with pytest.raises(Exception, match="not supported"):
        plugin.initialize()

    assert not plugin.available  # The socket exists until finalize().
    plugin.finalize()
    assert not plugin.available


def test_a_socket_closed_by_hand_is_not_available(pairs):
    plugin = pairs(free_address())
    plugin.initialize()

    plugin.socket.close()

    assert not plugin.available


def test_a_subclass_that_sets_available_keeps_its_value():
    assert OwnFlag().available


def test_importing_the_plugins_does_not_import_the_driver():
    code = (
        "import sys; from PyOrchestrate.core.plugins import PostgreSQLPlugin; "
        "print('psycopg' in sys.modules)"
    )

    run = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert run.stdout.strip() == "False"
