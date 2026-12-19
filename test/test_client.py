import threading
import time

import pytest

from PyOrchestrate import client as client_module
from PyOrchestrate.cli import CLIConstants, CommandClient
from PyOrchestrate.client import OrchestratorUnavailable, request
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode

ADDRESS = "tcp://127.0.0.1:5667"
NOBODY = "tcp://127.0.0.1:5668"


def make_orchestrator() -> Orchestrator:
    return Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=ADDRESS,
        ),
        name="client_orchestrator",
    )


@pytest.fixture
def orchestrator():
    result = make_orchestrator()
    yield result
    result.shutdown()


@pytest.fixture
def tracked_channels(monkeypatch):
    opened = []
    closed = []

    class TrackedChannel(client_module.MessageChannel):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            opened.append((self, threading.get_ident()))

        def close(self):
            closed.append((self, threading.get_ident()))
            super().close()

    monkeypatch.setattr(client_module, "MessageChannel", TrackedChannel)
    return opened, closed


def test_request_returns_success_payload(orchestrator):
    payload = request(ADDRESS, "ps", sender="test", timeout=5.0)

    assert payload["status"] == "success"
    assert "agents" in payload["data"]


def test_request_returns_error_payload_without_raising(orchestrator):
    payload = request(ADDRESS, "status", ["no_such_agent"], sender="test", timeout=5.0)

    assert payload["status"] == "error"
    assert payload["code"] == 404


def test_request_raises_unavailable_when_nobody_listens():
    started = time.monotonic()

    with pytest.raises(OrchestratorUnavailable, match=NOBODY) as error:
        request(NOBODY, "ps", sender="test", timeout=0.5)

    assert error.value.timed_out is True
    assert time.monotonic() - started < 3


class BrokenChannel:
    """A channel that cannot be opened at all, as for a malformed address.

    A real malformed address cannot be used here: `MessageChannel` leaves its
    ZeroMQ context open when `connect` fails, and the test process then hangs
    on exit. That is a bug of the core channel, tracked separately.
    """

    def __init__(self, a_type, zmq_address):
        raise ValueError(f"Invalid argument: {zmq_address}")


def test_request_raises_unavailable_when_the_channel_cannot_open(monkeypatch):
    monkeypatch.setattr(client_module, "MessageChannel", BrokenChannel)

    with pytest.raises(OrchestratorUnavailable, match="Invalid argument") as error:
        request("not-a-zmq-address", "ps", sender="test", timeout=0.5)

    assert error.value.timed_out is False


def test_request_closes_its_channel_in_the_calling_thread(
    orchestrator, tracked_channels
):
    opened, closed = tracked_channels

    request(ADDRESS, "ps", sender="test", timeout=5.0)

    assert len(opened) == 1
    assert closed == opened


def test_request_works_again_after_orchestrator_restart():
    first = make_orchestrator()
    try:
        assert request(ADDRESS, "ps", sender="test", timeout=5.0)["status"] == "success"
    finally:
        first.shutdown()

    second = make_orchestrator()
    try:
        assert request(ADDRESS, "ps", sender="test", timeout=5.0)["status"] == "success"
    finally:
        second.shutdown()


def test_cli_client_returns_none_when_nobody_listens(monkeypatch):
    monkeypatch.setattr(CLIConstants, "COMMAND_TIMEOUT", 0.5)

    assert CommandClient(NOBODY).send_command("ps") is None


def test_cli_client_reports_transport_failure_as_runtime_error(monkeypatch):
    monkeypatch.setattr(client_module, "MessageChannel", BrokenChannel)

    with pytest.raises(RuntimeError, match="Communication error"):
        CommandClient("not-a-zmq-address").send_command("ps")


def test_cli_client_closes_its_channel(orchestrator, tracked_channels):
    opened, closed = tracked_channels

    payload = CommandClient(ADDRESS).send_command("ps")

    assert payload is not None and payload["status"] == "success"
    assert len(opened) == 1
    assert closed == opened


@pytest.mark.parametrize("timeout", [0, -1])
def test_request_rejects_a_timeout_that_is_not_positive(timeout):
    """A negative timeout became `poll(-1000)`, which blocks forever."""
    with pytest.raises(ValueError, match="timeout"):
        request(NOBODY, "ps", sender="test", timeout=timeout)
