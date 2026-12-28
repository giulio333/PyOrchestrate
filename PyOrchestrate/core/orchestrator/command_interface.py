"""
Command Interface for Orchestrator.

This module provides the CommandInterface class that manages external command
processing for the orchestrator. It encapsulates ZeroMQ command channel setup,
command handler integration, and message processing logic.
"""

import json
import queue
import time
from dataclasses import dataclass
from typing import Any, Optional, TYPE_CHECKING

from PyOrchestrate.core.utilities.messaging import (
    MessageChannel,
    ServiceMessage,
    is_local_only,
)
from PyOrchestrate.core.utilities.command_handler import (
    CommandException,
    CommandHandler,
    check_request_payload,
)
from PyOrchestrate.core.orchestrator.call_ledger import client_name
from PyOrchestrate.core.orchestrator.channel_handler import ChannelHandler
from PyOrchestrate.core.orchestrator.event_store import EventStore
from PyOrchestrate.core.orchestrator.service_call import Outcome

if TYPE_CHECKING:
    from loguru import Logger


@dataclass(frozen=True)
class _ClientReply:
    """Answer a client of the command interface, once the socket thread gets to it."""

    outbox: "queue.SimpleQueue[_Answer]"
    identity: bytes
    request_id: Any
    client: str
    args: list
    started: float

    def send(self, outcome: Outcome) -> None:
        self.outbox.put(_Answer(self, outcome, time.monotonic() - self.started))


@dataclass(frozen=True)
class _Answer:
    """The outcome of an ``invoke``, to be recorded and sent."""

    reply: _ClientReply
    outcome: Outcome
    seconds: float


class CommandInterface:
    """
    Manages external command interface for orchestrator.

    The CommandInterface encapsulates all logic for handling external commands
    from CLI clients. It manages:
    - ZeroMQ ROUTER socket for command communication
    - CommandHandler for executing commands
    - ChannelHandler for async message processing
    - Event tracking for command execution

    This class provides clean lifecycle management with start/stop methods
    and automatic error handling with event store integration.

    ``invoke`` is answered later: the socket thread hands the call to the
    `CapabilityBroker` with the identity of the client, and goes back to receiving
    at once. The outcome is queued by whoever has it, and the socket thread records
    it in the event history and sends it after its next poll (every 50 ms at most).
    So no thread waits for a call, and a slow capability does not hold up ``ps`` or
    the calls to other Services. Every other command is executed and answered in
    the socket thread, in arrival order.

    Example:
        ```python
        cmd_interface = CommandInterface(
            orchestrator=orchestrator,
            zmq_address="tcp://127.0.0.1:5555",
            allowed_commands={"ps", "shutdown"},
            event_store=event_store,
            logger=logger
        )

        # Start command interface
        cmd_interface.start()

        # Later, during shutdown
        cmd_interface.stop()
        ```

    Thread Safety:
        This class is thread-safe. The ChannelHandler runs in a separate thread
        and handles command messages asynchronously.
    """

    def __init__(
        self,
        orchestrator,
        zmq_address: str,
        allowed_commands: set[str] | str | None,
        event_store: EventStore,
        logger: "Logger",
    ):
        """
        Initialize the command interface.

        Args:
            orchestrator: Orchestrator instance (for command execution)
            zmq_address: ZeroMQ address for command channel (e.g.,
                "tcp://127.0.0.1:5555"). An address reachable from other hosts,
                such as "tcp://*:5555", is bound as asked and logs a warning:
                the interface authenticates nobody.
            allowed_commands: Set of allowed commands, preset name, or None for all
            event_store: EventStore for tracking command execution
            logger: Logger instance for logging
        """
        self.orchestrator = orchestrator
        self.zmq_address = zmq_address
        self.event_store = event_store
        self.logger = logger

        self.clients_seen: dict[str, float] = {}
        """When each client last sent a request, as ``time.time()``.

        By `client_name`, which goes by what the client says it is.
        """

        # Create command channel (ZeroMQ ROUTER socket)
        self.command_channel = MessageChannel("zmq_router", zmq_address)

        # Create command handler
        self.command_handler = CommandHandler(orchestrator, allowed_commands)

        # Channel handler (will be started later)
        self._channel_handler: Optional[ChannelHandler] = None

        # Outcomes come from any thread, but only the channel handler thread owns the
        # socket: it empties this.
        self._outbox: "queue.SimpleQueue[_Answer]" = queue.SimpleQueue()

        if not is_local_only(zmq_address):
            self.logger.warning(
                f"Command interface bound to {zmq_address}, which is reachable "
                "from other hosts. It performs no authentication: any client "
                "that reaches the port can run the allowed commands, including "
                "'shutdown' and, through 'invoke', every capability of the "
                "Services, those with side effects too when 'invoke-control' is "
                "allowed. Bind tcp://127.0.0.1:5555 for local-only access, or "
                "restrict allowed_commands."
            )

        self.logger.debug(f"Command interface initialized on ZMQ: {zmq_address}")

    def start(self) -> None:
        """
        Start the command interface.

        Creates and starts a ChannelHandler thread to process incoming
        command messages asynchronously. The handler will continuously
        poll the command channel and invoke handle_command for each message.

        This method should be called during orchestrator initialization.

        Raises:
            RuntimeError: If command interface is already started
        """
        if self._channel_handler is not None:
            raise RuntimeError("Command interface is already started")

        self._channel_handler = ChannelHandler(
            channel=self.command_channel,
            message_handler=self.handle_command,
            name="OrchestratorCommandHandler",
            logger=self.logger,
            # Short, because the replies of `invoke` wait for the next poll.
            poll_timeout=0.05,
            after_poll=self._send_ready_replies,
        )
        self._channel_handler.start()
        self.logger.debug("Command interface started successfully")

    def stop(self, timeout: float = 2.0) -> None:
        """
        Stop the command interface gracefully.

        Stops the channel handler thread and closes the command channel.
        This method blocks until the handler thread terminates or timeout expires.

        The answers that are ready are sent first. The orchestrator closes the
        `CapabilityBroker` before it stops the interface, so every call has one.

        Args:
            timeout: Maximum time to wait for handler thread to stop (seconds)
        """
        if self._channel_handler:
            self._channel_handler.stop(timeout=timeout)
            self._channel_handler = None

        if self.command_channel:
            self.command_channel.close()

        self.logger.debug("Command interface stopped")

    def handle_command(self, request_msg: ServiceMessage) -> None:
        """
        Process external command from CLI client.

        This method is invoked by ChannelHandler for each incoming command message.
        It validates the request, executes the command via CommandHandler, tracks
        errors to event store, and sends response back to the client.

        An ``invoke`` is only started here, and answered once its outcome is known.

        Args:
            request_msg: ServiceMessage containing command request

        Error Handling:
            - Validation errors are tracked to event store and returned as error responses
            - Command execution errors are caught, logged, tracked, and returned as error responses
            - All errors result in structured ServiceMessage error responses sent back to client
        """
        request_id = None

        try:
            cmd_data = request_msg.payload
            check_request_payload(cmd_data)
            self.clients_seen[client_name(request_msg.sender)] = time.time()
            command = cmd_data.get("command")
            request_id = cmd_data.get("request_id")

            # Validate command presence
            if not command:
                raise ValueError("Command is required")

            if command == "invoke":
                self._start_invoke(request_msg, request_id)
                return

            response_msg = self._execute(request_msg, request_id)

            # Send response back through command channel
            assert self.command_channel, "Command channel not initialized"
            self.command_channel.send("cli", response_msg)

        except Exception as e:
            # Outer exception handler for validation and unexpected errors
            self.logger.error(f"Error processing external command: {e}")
            self._record_error(e)

            # Send error response if channel is available
            if self.command_channel:
                self.command_channel.send(
                    "cli",
                    ServiceMessage.create_command_response(
                        sender="orchestrator",
                        status="error",
                        error=str(e),
                        # A rejected request carries its own code (400).
                        code=getattr(e, "code", 0),
                        request_id=request_id,
                    ),
                )

    def _execute(self, request_msg: ServiceMessage, request_id: Any) -> ServiceMessage:
        """
        Execute a command and return its response, errors included.

        Args:
            request_msg: The validated command request.
            request_id: Identifier of the request, echoed in an error response.

        Returns:
            ServiceMessage: The response to send to the client.
        """
        try:
            return self.command_handler.execute_command_msg(request_msg)
        except Exception as e:
            # Convert command execution errors to structured error responses
            self.logger.warning(f"Command handling failed: {e}")
            self._record_error(e)
            return ServiceMessage.create_command_response(
                sender="orchestrator",
                status="error",
                error=str(e),
                request_id=request_id,
            )

    def _start_invoke(self, request_msg: ServiceMessage, request_id: Any) -> None:
        """
        Hand an ``invoke`` to the broker, to be answered when its outcome is known.

        Args:
            request_msg: The validated ``invoke`` request.
            request_id: Identifier of the request.
        """
        identity = self.command_channel.last_identity
        if identity is None:
            raise RuntimeError("no client identity to answer the invoke to")
        args = request_msg.payload.get("args", [])
        reply = _ClientReply(
            self._outbox,
            identity,
            request_id,
            client_name(request_msg.sender),
            args,
            time.monotonic(),
        )
        try:
            call = self.command_handler.service_call(
                args, sender=request_msg.sender, received_at=time.time(), reply=reply
            )
        except CommandException as error:
            self.command_channel.send_to(
                identity,
                ServiceMessage.create_command_response(
                    sender="command_handler",
                    status="error",
                    error=str(error),
                    code=error.code,
                    request_id=request_id,
                ),
            )
            return
        self.orchestrator.capability_broker.submit(call)

    def _send_ready_replies(self) -> None:
        """
        Record and send the outcomes that are ready; runs in the socket thread.
        """
        while True:
            try:
                answer = self._outbox.get_nowait()
            except queue.Empty:
                return
            for step in (self._record_invoke, self._answer):
                try:
                    step(answer)
                except Exception as error:
                    # The other clients still wait for theirs.
                    self.logger.error(f"Failed to finish an invoke: {error}")

    def _answer(self, answer: _Answer) -> None:
        """Send the outcome of an ``invoke`` to its client."""
        reply, outcome = answer.reply, answer.outcome
        service, capability = reply.args[:2]
        error = outcome.error
        self.command_channel.send_to(
            reply.identity,
            ServiceMessage.create_command_response(
                sender="command_handler",
                status="error" if error else "success",
                error=str(error) if error else None,
                reason=error.reason if error else None,
                error_data=error.data if error else None,
                code=error.code if error else 0,
                data=(
                    None
                    if error
                    else {
                        "service": service,
                        "replica": outcome.replica,
                        "capability": capability,
                        "result": outcome.result,
                    }
                ),
                request_id=reply.request_id,
            ),
        )

    def _record_invoke(self, answer: _Answer) -> None:
        """Record one ``invoke`` in the event store; the result is not kept."""
        reply, outcome = answer.reply, answer.outcome
        service, capability, *rest = reply.args
        data = {
            "service": service,
            "client": reply.client,
            "capability": capability,
            "outcome": str(outcome.error.code) if outcome.error else "ok",
            "duration_ms": str(round(answer.seconds * 1000)),
            "args": json.dumps(rest[0] if rest else {}, default=str),
        }
        if outcome.side_effects is not None:
            data["side_effects"] = str(outcome.side_effects)
        self.event_store.record(
            category="capability",
            event_name="CAPABILITY_INVOKED",
            agent=outcome.replica,
            severity="ERROR" if outcome.error else "INFO",
            data=data,
        )

    def _record_error(self, error: Exception) -> None:
        """
        Track a command error in the event store.

        Args:
            error: The error raised while handling the command.
        """
        self.event_store.record(
            category="cli",
            event_name="CLI_ERROR",
            severity="ERROR",
            data={"error": str(error)},
        )

    def is_running(self) -> bool:
        """
        Check if command interface is currently running.

        Returns:
            bool: True if channel handler is running, False otherwise
        """
        return self._channel_handler is not None and self._channel_handler.is_running()
