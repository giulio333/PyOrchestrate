import threading
import time

import pytest

from PyOrchestrate import client as client_module
from PyOrchestrate.cli import CommandClient
from PyOrchestrate.client import OrchestratorUnavailable, request
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from test.submitting import free_address


def make_orchestrator(address: str) -> Orchestrator:
    return Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
        ),
        name="client_orchestrator",
    )


@pytest.fixture
def orchestrator(address):
    result = make_orchestrator(address)
    yield result
    result.shutdown()


@pytest.fixture
def tracked_channels(monkeypatch):
    opened = []
    closed = []

    class TrackedChannel(client_module.CommandConnection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            opened.append((self, threading.get_ident()))

        def close(self):
            closed.append((self, threading.get_ident()))
            super().close()

    monkeypatch.setattr(client_module, "CommandConnection", TrackedChannel)
    return opened, closed


def test_request_returns_success_payload(orchestrator, address):
    payload = request(address, "ps", sender="test", timeout=5.0)

    assert payload["status"] == "success"
    assert "agents" in payload["data"]


def test_request_returns_error_payload_without_raising(orchestrator, address):
    payload = request(address, "status", ["no_such_agent"], sender="test", timeout=5.0)

    assert payload["status"] == "error"
    assert payload["code"] == 404


def test_request_raises_unavailable_when_nobody_listens():
    nobody = free_address()
    started = time.monotonic()

    with pytest.raises(OrchestratorUnavailable, match=nobody) as error:
        request(nobody, "ps", sender="test", timeout=0.5)

    assert error.value.timed_out is True
    assert time.monotonic() - started < 3


def test_request_raises_unavailable_when_the_channel_cannot_open():
    with pytest.raises(OrchestratorUnavailable, match="Invalid argument") as error:
        request("not-a-zmq-address", "ps", sender="test", timeout=0.5)

    assert error.value.timed_out is False


def test_request_closes_its_channel_in_the_calling_thread(
    orchestrator, tracked_channels, address
):
    opened, closed = tracked_channels

    request(address, "ps", sender="test", timeout=5.0)

    assert len(opened) == 1
    assert closed == opened


def test_request_works_again_after_orchestrator_restart(address):
    first = make_orchestrator(address)
    try:
        assert request(address, "ps", sender="test", timeout=5.0)["status"] == "success"
    finally:
        first.shutdown()

    second = make_orchestrator(address)
    try:
        assert request(address, "ps", sender="test", timeout=5.0)["status"] == "success"
    finally:
        second.shutdown()


def test_cli_client_returns_none_when_nobody_listens():
    assert CommandClient(free_address()).send_command("ps", timeout=0.5) is None


def test_cli_client_reports_transport_failure_as_runtime_error():
    with pytest.raises(RuntimeError, match="Communication error"):
        CommandClient("not-a-zmq-address").send_command("ps")


def test_cli_client_closes_its_channel(orchestrator, tracked_channels, address):
    opened, closed = tracked_channels

    payload = CommandClient(address).send_command("ps")

    assert payload is not None and payload["status"] == "success"
    assert len(opened) == 1
    assert closed == opened


@pytest.mark.parametrize("timeout", [0, -1])
def test_request_rejects_a_timeout_that_is_not_positive(timeout):
    """A negative timeout became `poll(-1000)`, which blocks forever."""
    with pytest.raises(ValueError, match="timeout"):
        request(free_address(), "ps", sender="test", timeout=timeout)
