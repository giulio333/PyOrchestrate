"""check_plugin: the required rules of a plugin, run from a test."""

import itertools
import os
import socket
import threading
import time
from datetime import timedelta

import pytest

from PyOrchestrate.core.plugins import (
    AgentHeartbeatTimerPlugin,
    PluginProtocol,
    PostgreSQLPlugin,
    SocketType,
    ZeroMQPair,
    ZeroMQPoller,
    ZeroMQPubSub,
    ZeroMQPushPull,
    ZeroMQReqRep,
    ZeroMQRouterDealer,
)
from PyOrchestrate.core.plugins import testing
from PyOrchestrate.core.plugins.testing import check_plugin

_REFUSED = "nope://x"
_COUNTER = itertools.count()


class Good(PluginProtocol):
    def __init__(self, path: str = "x") -> None:
        self.path = path
        self._open = False

    @property
    def available(self) -> bool:
        return self._open

    def initialize(self):
        if self.path == "missing":
            raise FileNotFoundError(self.path)
        self._open = True

    def finalize(self):
        self._open = False


class Bare(PluginProtocol):
    def initialize(self):
        pass

    def finalize(self):
        pass


class Numbered(Good):
    def __init__(self):
        super().__init__()
        self.number = next(_COUNTER)


class Slow(Good):
    def __init__(self):
        super().__init__()
        self.timeout = timedelta(seconds=1)


class Holding(Good):
    def __init__(self):
        super().__init__()
        self.other = Good()


class NeedsStart(Good):
    def __init__(self):
        super().__init__()
        self._file = None

    def finalize(self):
        assert self._file is not None
        self._file.close()


class Once(Good):
    def finalize(self):
        if not self._open:
            raise RuntimeError("already closed")
        self._open = False


class NeedsStartTolerated(Once):
    """Fails only when finalized twice after a start."""

    def __init__(self):
        super().__init__()
        self._closed = False

    def finalize(self):
        if self._closed:
            raise RuntimeError("closed twice")
        self._closed = self._open
        self._open = False


class NeverAvailable(Good):
    @property
    def available(self) -> bool:
        return False


class StaysAvailable(Good):
    def finalize(self):
        pass


class Leaking(Good):
    release = threading.Event()

    def initialize(self):
        threading.Thread(target=self.release.wait, daemon=True).start()
        self._open = True


class Sleeping(Good):
    def finalize(self):
        if self._open:
            time.sleep(0.3)
        self._open = False


class Hanging(Good):
    release = threading.Event()

    def finalize(self):
        if self._open:
            self.release.wait()


class Silent(Good):
    """Hides a failed start instead of raising."""

    def initialize(self):
        self._open = self.path != "missing"


class Unclean(Good):
    def initialize(self):
        if self.path == "missing":
            self._half = True
            raise FileNotFoundError(self.path)
        self._open = True

    def finalize(self):
        if getattr(self, "_half", False):
            raise RuntimeError("cannot clean up")
        self._open = False


@pytest.mark.parametrize("plugin_class", [Good, Bare])
def test_a_plugin_that_follows_the_rules_passes(plugin_class):
    check_plugin(plugin_class)


def test_a_broken_one_that_raises_and_cleans_up_passes():
    check_plugin(Good, broken=lambda: Good("missing"))


@pytest.mark.parametrize(
    "plugin_class, message",
    [
        (Numbered, "two plugins made the same way are not equal"),
        (Slow, "apply\\(\\) refuses the plugin.*timedelta"),
        (Holding, "holds another plugin"),
        (NeedsStart, "finalize\\(\\) without initialize\\(\\) raised"),
        (NeedsStartTolerated, "closed twice"),
        (NeverAvailable, "not available after initialize"),
        (StaysAvailable, "still available after finalize"),
    ],
)
def test_a_broken_rule_is_named(plugin_class, message):
    with pytest.raises(AssertionError, match=message):
        check_plugin(plugin_class)


def test_a_thread_left_running_is_named():
    try:
        with pytest.raises(AssertionError, match="left a thread running"):
            check_plugin(Leaking)
    finally:
        Leaking.release.set()


def test_a_slow_finalize_is_named(monkeypatch):
    monkeypatch.setattr(testing, "_FINALIZE_SECONDS", 0.1)

    with pytest.raises(AssertionError, match="finalize\\(\\) took"):
        check_plugin(Sleeping)


def test_a_finalize_that_never_returns_is_named(monkeypatch):
    monkeypatch.setattr(testing, "_HANG_SECONDS", 0.5)

    try:
        with pytest.raises(AssertionError, match="finalize\\(\\) did not return"):
            check_plugin(Hanging)
    finally:
        Hanging.release.set()


@pytest.mark.parametrize(
    "plugin_class, message",
    [
        (Silent, "did not raise"),
        (Unclean, "finalize\\(\\) after a failed initialize\\(\\) raised"),
    ],
)
def test_a_failed_start_is_checked(plugin_class, message):
    with pytest.raises(AssertionError, match=message):
        check_plugin(plugin_class, broken=lambda: plugin_class("missing"))


def test_what_is_not_a_plugin_is_refused():
    with pytest.raises(AssertionError, match="PluginProtocol"):
        check_plugin(lambda: object())  # type: ignore[arg-type, return-value]


def test_the_pickle_is_only_for_process_agents():
    class Local(Good):
        pass

    with pytest.raises(AssertionError, match="must support spawn"):
        check_plugin(Local)
    check_plugin(Local, process=False)


def free_address() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"tcp://127.0.0.1:{probe.getsockname()[1]}"


_ZEROMQ = {
    "pub": lambda address: ZeroMQPubSub(address, SocketType.PUB),
    "sub": lambda address: ZeroMQPubSub(address, SocketType.SUB),
    "req": lambda address: ZeroMQReqRep(address, SocketType.REQ),
    "rep": lambda address: ZeroMQReqRep(address, SocketType.REP),
    "push": lambda address: ZeroMQPushPull(address, SocketType.PUSH),
    "pull": lambda address: ZeroMQPushPull(address, SocketType.PULL),
    "router": lambda address: ZeroMQRouterDealer(address, SocketType.ROUTER),
    "dealer": lambda address: ZeroMQRouterDealer(address, SocketType.DEALER),
    "pair": lambda address: ZeroMQPair(address),
}


@pytest.mark.parametrize("name", _ZEROMQ)
def test_the_zeromq_plugins_pass(name):
    address = free_address()
    make = _ZEROMQ[name]

    check_plugin(lambda: make(address), broken=lambda: make(_REFUSED))


@pytest.mark.parametrize("make", [ZeroMQPoller, AgentHeartbeatTimerPlugin])
def test_the_other_shipped_agent_plugins_pass(make):
    check_plugin(make)


@pytest.mark.skipif(
    "PYORCHESTRATE_TEST_POSTGRES_DSN" not in os.environ,
    reason="needs a PostgreSQL server",
)
def test_the_postgresql_plugin_passes():
    check_plugin(
        lambda: PostgreSQLPlugin(dsn_env="PYORCHESTRATE_TEST_POSTGRES_DSN"),
        broken=lambda: PostgreSQLPlugin(dsn_env="PYORCHESTRATE_TEST_UNSET_DSN"),
    )


class UsesOwner(Good):
    def set_owner(self, owner):
        self._owner = owner

    def initialize(self):
        self._owner.logger.info(f"{self._owner.name} is starting")
        self._owner.send_message(None)
        super().initialize()


class AvailableRaises(Good):
    @property
    def available(self) -> bool:
        return self._missing.is_set()  # type: ignore[attr-defined]


class AvailableTooEarly(Good):
    @property
    def available(self) -> bool:
        return True


class LeakingThenFailing(Good):
    release = threading.Event()

    def initialize(self):
        if self.path == "missing":
            threading.Thread(target=self.release.wait, daemon=True).start()
            raise FileNotFoundError(self.path)
        self._open = True


class Counting(Good):
    """Never available, and counts how often it is finalized once started."""

    closed: list[str] = []

    def finalize(self):
        if self._open:
            self.closed.append(self.path)
        self._open = False

    @property
    def available(self) -> bool:
        return False


class HangingUnstarted(Good):
    release = threading.Event()

    def finalize(self):
        if not self._open:
            self.release.wait()
        self._open = False


def test_a_plugin_that_uses_its_owner_passes():
    check_plugin(UsesOwner)


@pytest.mark.parametrize(
    "plugin_class, message",
    [
        (AvailableRaises, "available raised AttributeError"),
        (AvailableTooEarly, "available before initialize"),
    ],
)
def test_a_wrong_available_is_named(plugin_class, message):
    with pytest.raises(AssertionError, match=message):
        check_plugin(plugin_class)


def test_a_thread_left_by_a_failed_start_is_named():
    try:
        with pytest.raises(AssertionError, match="left a thread running"):
            check_plugin(
                LeakingThenFailing, broken=lambda: LeakingThenFailing("missing")
            )
    finally:
        LeakingThenFailing.release.set()


def test_a_plugin_is_closed_when_the_check_fails():
    Counting.closed.clear()

    with pytest.raises(AssertionError, match="not available after initialize"):
        check_plugin(Counting)

    assert Counting.closed == ["x"]


def test_a_finalize_that_hangs_without_a_start_is_named(monkeypatch):
    monkeypatch.setattr(testing, "_HANG_SECONDS", 0.5)

    threading.Timer(3, HangingUnstarted.release.set).start()  # Frees a red run.
    try:
        with pytest.raises(AssertionError, match="did not return"):
            check_plugin(HangingUnstarted)
    finally:
        HangingUnstarted.release.set()
