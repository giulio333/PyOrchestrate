"""
Unit tests for CommandInterface.

Tests the command interface functionality including initialization, lifecycle management,
command handling, error handling, and event tracking.
"""

import json
import subprocess
import sys
import unittest
from unittest.mock import MagicMock
import time

from PyOrchestrate.core.orchestrator.command_interface import CommandInterface
from PyOrchestrate.core.orchestrator.event_store import EventStore
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.messaging import ServiceMessage, is_local_only
from test.submitting import free_address
from loguru import logger
import pytest
import zmq

CLIENT = b"client"
"""The identity a request comes from, and its answer goes to."""


class TestCommandInterface(unittest.TestCase):
    """Test suite for CommandInterface class."""

    def setUp(self):
        """Set up test fixtures."""
        self.orchestrator = MagicMock()
        self.zmq_address = free_address()
        self.event_store = EventStore(capacity=100)
        self.logger = logger

        # Create command interface
        self.cmd_interface = CommandInterface(
            orchestrator=self.orchestrator,
            zmq_address=self.zmq_address,
            allowed_commands={"ps", "shutdown"},
            event_store=self.event_store,
            logger=self.logger,
        )

    def tearDown(self):
        """Clean up test fixtures."""
        if hasattr(self, "cmd_interface"):
            if self.cmd_interface._channel_handler:
                self.cmd_interface.stop()
            # Close the ZMQ socket properly
            if hasattr(self.cmd_interface, "command_channel"):
                self.cmd_interface.command_channel.close()
            time.sleep(0.1)  # Give ZMQ time to release the port

    def test_initialization(self):
        """Test CommandInterface initialization."""
        self.assertEqual(self.cmd_interface.orchestrator, self.orchestrator)
        self.assertEqual(self.cmd_interface.zmq_address, self.zmq_address)
        self.assertEqual(self.cmd_interface.event_store, self.event_store)
        self.assertIsNotNone(self.cmd_interface.command_channel)
        self.assertIsNotNone(self.cmd_interface.command_handler)
        self.assertIsNone(self.cmd_interface._channel_handler)

    def test_start(self):
        """Test starting the command interface."""
        self.cmd_interface.start()

        self.assertIsNotNone(self.cmd_interface._channel_handler)
        self.assertTrue(self.cmd_interface.is_running())

    def test_start_already_started(self):
        """Test that starting an already started interface raises error."""
        self.cmd_interface.start()

        with self.assertRaises(RuntimeError) as ctx:
            self.cmd_interface.start()

        self.assertIn("already started", str(ctx.exception))

    def test_stop(self):
        """Test stopping the command interface."""
        self.cmd_interface.start()
        self.assertTrue(self.cmd_interface.is_running())

        self.cmd_interface.stop()

        self.assertFalse(self.cmd_interface.is_running())
        self.assertIsNone(self.cmd_interface._channel_handler)

    def test_stop_not_started(self):
        """Test that stopping a non-started interface doesn't raise error."""
        # Should not raise any exception
        self.cmd_interface.stop()

    def test_handle_command_success(self):
        """Test successful command handling."""
        # Mock command handler response
        success_response = ServiceMessage.create_command_response(
            sender="command_handler",
            status="success",
            data={"result": "test_data"},
            request_id="test_123",
        )
        self.cmd_interface.command_handler.execute_command_msg = MagicMock(
            return_value=success_response
        )

        # Mock command channel
        self.cmd_interface.command_channel = MagicMock()

        # Create command request
        request_msg = ServiceMessage.create_command(
            sender="cli_client",
            command="ps",
            args=[],
            request_id="test_123",
        )

        # Handle command
        self.cmd_interface.handle_command((CLIENT, request_msg))

        # Verify command handler was called
        self.cmd_interface.command_handler.execute_command_msg.assert_called_once_with(
            request_msg
        )

        # Verify response was sent
        self.cmd_interface.command_channel.send_to.assert_called_once_with(
            CLIENT, success_response
        )

    def test_handle_command_execution_error(self):
        """Test command handling when execution fails."""
        # Mock command handler to raise exception
        self.cmd_interface.command_handler.execute_command_msg = MagicMock(
            side_effect=Exception("Command execution failed")
        )

        # Mock command channel
        self.cmd_interface.command_channel = MagicMock()

        # Create command request
        request_msg = ServiceMessage.create_command(
            sender="cli_client",
            command="ps",
            args=[],
            request_id="test_456",
        )

        # Handle command
        self.cmd_interface.handle_command((CLIENT, request_msg))

        # Verify error was tracked to event store
        events = self.event_store.last(n=10)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_name, "CLI_ERROR")
        self.assertEqual(events[0].severity, "ERROR")

        # Verify error response was sent
        call_args = self.cmd_interface.command_channel.send_to.call_args
        self.assertEqual(call_args[0][0], CLIENT)
        response_msg = call_args[0][1]
        self.assertEqual(response_msg.payload["status"], "error")
        self.assertIn("Command execution failed", response_msg.payload["error"])
        self.assertEqual(response_msg.payload["request_id"], "test_456")

    def test_handle_command_validation_error(self):
        """Test command handling with validation error (empty command)."""
        # Mock command channel
        self.cmd_interface.command_channel = MagicMock()

        # Create command request with empty command
        request_msg = ServiceMessage.create_command(
            sender="cli_client",
            command="",  # Empty command
            args=[],
            request_id="test_789",
        )

        # Handle command
        self.cmd_interface.handle_command((CLIENT, request_msg))

        # Verify error was tracked to event store
        events = self.event_store.last(n=10)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_name, "CLI_ERROR")

        # Verify error response was sent
        call_args = self.cmd_interface.command_channel.send_to.call_args
        response_msg = call_args[0][1]
        self.assertEqual(response_msg.payload["status"], "error")
        self.assertIn("Command is required", response_msg.payload["error"])
        self.assertEqual(response_msg.payload["request_id"], "test_789")

    def test_handle_command_with_request_id(self):
        """Test that request_id is preserved in responses."""
        # Mock command handler response
        success_response = ServiceMessage.create_command_response(
            sender="command_handler",
            status="success",
            data={},
            request_id="unique_request_id",
        )
        self.cmd_interface.command_handler.execute_command_msg = MagicMock(
            return_value=success_response
        )

        # Mock command channel
        self.cmd_interface.command_channel = MagicMock()

        # Create command request with specific request_id
        request_msg = ServiceMessage.create_command(
            sender="cli_client",
            command="ps",
            args=[],
            request_id="unique_request_id",
        )

        # Handle command
        self.cmd_interface.handle_command((CLIENT, request_msg))

        # Verify response has correct request_id
        call_args = self.cmd_interface.command_channel.send_to.call_args
        response_msg = call_args[0][1]
        self.assertEqual(response_msg.payload["request_id"], "unique_request_id")

    def test_is_running_false_when_not_started(self):
        """Test is_running returns False when not started."""
        self.assertFalse(self.cmd_interface.is_running())

    def test_is_running_true_when_started(self):
        """Test is_running returns True when started."""
        self.cmd_interface.start()
        self.assertTrue(self.cmd_interface.is_running())

    def test_is_running_false_after_stop(self):
        """Test is_running returns False after stop."""
        self.cmd_interface.start()
        self.cmd_interface.stop()
        self.assertFalse(self.cmd_interface.is_running())

    def test_event_tracking_on_error(self):
        """Test that errors are properly tracked to event store."""
        # Mock command handler to raise exception
        self.cmd_interface.command_handler.execute_command_msg = MagicMock(
            side_effect=Exception("Test error")
        )

        # Mock command channel
        self.cmd_interface.command_channel = MagicMock()

        # Create command request
        request_msg = ServiceMessage.create_command(
            sender="cli_client", command="test", args=[], request_id="test_001"
        )

        # Handle command
        self.cmd_interface.handle_command((CLIENT, request_msg))

        # Check event store
        events = self.event_store.last(n=10)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].category, "cli")
        self.assertEqual(events[0].event_name, "CLI_ERROR")
        self.assertEqual(events[0].severity, "ERROR")
        if events[0].data:
            self.assertEqual(events[0].data["error"], "Test error")

    def test_multiple_command_handling(self):
        """Test handling multiple commands sequentially."""
        # Mock command handler
        success_response = ServiceMessage.create_command_response(
            sender="handler", status="success", data={}, request_id="test"
        )
        self.cmd_interface.command_handler.execute_command_msg = MagicMock(
            return_value=success_response
        )

        # Mock command channel
        self.cmd_interface.command_channel = MagicMock()

        # Handle multiple commands
        for i in range(3):
            request_msg = ServiceMessage.create_command(
                sender="cli", command=f"cmd_{i}", args=[], request_id=f"req_{i}"
            )
            self.cmd_interface.handle_command((CLIENT, request_msg))

        # Verify all commands were processed
        self.assertEqual(
            self.cmd_interface.command_handler.execute_command_msg.call_count, 3
        )
        self.assertEqual(self.cmd_interface.command_channel.send_to.call_count, 3)

    def test_allowed_commands_parameter(self):
        """Test that allowed_commands is passed to CommandHandler."""
        # Create interface with specific allowed commands
        cmd_interface = CommandInterface(
            orchestrator=self.orchestrator,
            zmq_address=free_address(),
            allowed_commands={"ps", "status", "shutdown"},
            event_store=self.event_store,
            logger=self.logger,
        )

        # Verify command handler was created (we can't directly check allowed_commands,
        # but we can verify the handler exists)
        self.assertIsNotNone(cmd_interface.command_handler)

    def test_allowed_commands_none(self):
        """Test that allowed_commands can be None (all commands allowed)."""
        # Create interface with None allowed_commands
        cmd_interface = CommandInterface(
            orchestrator=self.orchestrator,
            zmq_address=free_address(),
            allowed_commands=None,
            event_store=self.event_store,
            logger=self.logger,
        )

        # Verify command handler was created
        self.assertIsNotNone(cmd_interface.command_handler)


class TestIsLocalOnly(unittest.TestCase):
    """`is_local_only` decides whether binding an endpoint deserves a warning."""

    def test_reachable_addresses(self):
        """Wildcards, routable addresses and unparseable hosts are reachable."""
        for address in (
            "tcp://*:5555",
            "tcp://0.0.0.0:5555",
            "tcp://[::]:5555",
            "tcp://:5555",
            "tcp://192.168.1.10:5555",
            "tcp://example.com:5555",
            # ZeroMQ also accepts an interface name here, which says nothing
            # about loopback, so it must not be taken for it.
            "tcp://eth0:5555",
            "not-an-endpoint",
        ):
            with self.subTest(address=address):
                self.assertFalse(is_local_only(address))

    def test_local_addresses(self):
        """Loopback and the non-TCP transports never leave the machine."""
        for address in (
            "tcp://127.0.0.1:5555",
            "tcp://127.5.5.5:5555",
            "tcp://localhost:5555",
            "tcp://[::1]:5555",
            "ipc:///tmp/orchestrator",
            "inproc://orchestrator",
        ):
            with self.subTest(address=address):
                self.assertTrue(is_local_only(address))


class TestBindExposureWarning(unittest.TestCase):
    """A command interface reachable from the network says so on startup."""

    def setUp(self):
        self.orchestrator = MagicMock()
        self.event_store = EventStore(capacity=100)
        self.messages: list[str] = []
        self._sink_id = logger.add(
            lambda message: self.messages.append(message), level="WARNING"
        )
        self.cmd_interface = None

    def tearDown(self):
        logger.remove(self._sink_id)
        if self.cmd_interface is not None:
            self.cmd_interface.command_channel.close()
            time.sleep(0.1)  # Give ZMQ time to release the port

    def _build(self, zmq_address: str) -> None:
        self.cmd_interface = CommandInterface(
            orchestrator=self.orchestrator,
            zmq_address=zmq_address,
            allowed_commands=None,
            event_store=self.event_store,
            logger=logger,
        )

    def test_warns_when_bound_beyond_this_machine(self):
        """The default used to be this address, unauthenticated and silent."""
        address = free_address().replace("127.0.0.1", "*")
        self._build(address)

        warnings = [text for text in self.messages if "no authentication" in text]
        self.assertEqual(len(warnings), 1)
        self.assertIn(address, warnings[0])

    def test_quiet_when_bound_to_loopback(self):
        """The default binding is local-only and has nothing to warn about."""
        self._build(free_address())

        self.assertEqual(
            [text for text in self.messages if "no authentication" in text], []
        )


class TestCommandInterfaceDefaults(unittest.TestCase):
    """The orchestrator does not expose its command port unless asked to."""

    def test_default_address_is_loopback(self):
        config = Orchestrator.Config()

        self.assertEqual(config.command_zmq_address, "tcp://127.0.0.1:5555")
        self.assertTrue(is_local_only(config.command_zmq_address))


if __name__ == "__main__":
    unittest.main()


@pytest.fixture
def listening_orchestrator(address):
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
        ),
        name="malformed_request_orchestrator",
    )

    yield result

    result.shutdown()


def _exchange(
    orchestrator: Orchestrator, *frames: bytes, socket_type: int = zmq.DEALER
) -> dict:
    """Send the frames as they are over a real socket and return the reply payload."""
    socket = zmq.Context.instance().socket(socket_type)
    socket.setsockopt(zmq.LINGER, 0)
    socket.connect(orchestrator.config.command_zmq_address)
    try:
        socket.send_multipart(frames)
        assert socket.poll(5000), "the orchestrator did not answer"
        return json.loads(socket.recv_multipart()[-1])["payload"]
    finally:
        socket.close()


def _envelope(payload, **fields) -> bytes:
    """The bytes of a request."""
    envelope = {"sender": "client", "event_name": "COMMAND", "payload": payload}
    return json.dumps({**envelope, **fields}).encode()


def _send_raw(orchestrator: Orchestrator, payload) -> dict:
    """Send one request over a real DEALER socket and return the reply payload."""
    return _exchange(orchestrator, _envelope(payload))


PS = {"command": "ps", "args": []}


@pytest.mark.parametrize("payload", ["ps", None, ["ps"]])
def test_a_request_whose_payload_is_not_an_object_gets_a_validation_error(
    listening_orchestrator, payload
):
    """
    The payload used to be read with ``.get()`` unchecked, so a string, a null
    or a list came back as ``'str' object has no attribute 'get'``.
    """
    response = _send_raw(listening_orchestrator, payload)

    assert response["status"] == "error"
    assert response["code"] == 400
    assert "payload must be an object" in response["error"]

    # The endpoint keeps serving well-formed requests afterwards.
    assert (
        _send_raw(listening_orchestrator, {"command": "ps", "args": []})["status"]
        == "success"
    )


@pytest.mark.parametrize(
    "frames, reason",
    [
        ([b"hello"], "not JSON"),
        ([b"\xff\xfe"], "not JSON"),
        ([b""], "not JSON"),
        ([b"[" * 100_000], "not JSON"),
        ([b'["ps"]'], "must be an object"),
        ([b'{"payload": {"command": "ps"}}'], "no sender, event_name"),
        ([_envelope(PS, timestamp="yesterday")], "yesterday"),
        ([_envelope(PS), b"more"], "2 frames"),
    ],
    ids=[
        "text",
        "binary",
        "empty",
        "nested",
        "list",
        "fields",
        "timestamp",
        "frames",
    ],
)
def test_a_message_that_is_not_a_request_gets_a_validation_error(
    listening_orchestrator, frames, reason
):
    """It used to be dropped, and its sender waited for the whole timeout."""
    response = _exchange(listening_orchestrator, *frames)

    assert response["status"] == "error"
    assert response["code"] == 400
    assert reason in response["error"]
    recorded = listening_orchestrator.event_bus.event_store.last(event_name="CLI_ERROR")
    assert any(reason in record.data["error"] for record in recorded)

    assert _send_raw(listening_orchestrator, PS)["status"] == "success"


def test_a_request_without_a_command_gets_a_validation_error(listening_orchestrator):
    response = _send_raw(listening_orchestrator, {"args": []})

    assert response["code"] == 400
    assert response["error"] == "Command is required"


def test_a_req_client_is_answered(listening_orchestrator):
    """REQ puts an empty frame before the message, which was taken for the message."""
    assert (
        _exchange(listening_orchestrator, _envelope(PS), socket_type=zmq.REQ)["status"]
        == "success"
    )
    assert (
        _exchange(listening_orchestrator, b"hello", socket_type=zmq.REQ)["code"] == 400
    )


DROPPED_INTERFACE_SCRIPT = """
import gc
from unittest.mock import MagicMock
from PyOrchestrate.core.orchestrator.command_interface import CommandInterface

interface = CommandInterface(MagicMock(), "{address}", None, MagicMock(), MagicMock())
del interface
gc.collect()
"""


def test_an_interface_that_was_never_started_can_be_dropped():
    """A reference cycle around its open socket makes the garbage collector hang."""
    script = DROPPED_INTERFACE_SCRIPT.replace("{address}", free_address())

    subprocess.run([sys.executable, "-c", script], check=True, timeout=30)
