"""
Command Interface for Orchestrator.

This module provides the CommandInterface class that manages external command
processing for the orchestrator. It encapsulates ZeroMQ command channel setup,
command handler integration, and message processing logic.
"""

import queue
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional, TYPE_CHECKING

from PyOrchestrate.core.utilities.messaging import (
    MessageChannel,
    ServiceMessage,
    is_local_only,
)
from PyOrchestrate.core.utilities.command_handler import (
    CommandHandler,
    check_request_payload,
)
from PyOrchestrate.core.orchestrator.call_ledger import client_name
from PyOrchestrate.core.orchestrator.channel_handler import ChannelHandler
from PyOrchestrate.core.orchestrator.event_store import EventStore

if TYPE_CHECKING:
    from loguru import Logger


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

    ``invoke`` is answered asynchronously: the request goes to a pool of worker
    threads together with the identity of the client, and the socket thread
    goes back to receiving at once. A worker queues the reply, and the socket
    thread sends it after its next poll (every 50 ms at most), so a slow
    capability does not hold up ``ps``, ``stop`` or other calls. Every other
    command is executed and answered in the socket thread, in arrival order.
    The arrival time of an ``invoke`` is taken in the socket thread and passed
    to the worker: the call's deadline counts from it, so a call that waited
    for a free worker past its deadline is answered 504 and never started.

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
        invoke_workers: int = 8,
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
            invoke_workers: Worker threads serving ``invoke`` commands, that is
                the capability calls that can be waiting at once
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

        # `invoke` runs here; the replies come back through the outbox, which
        # only the channel handler thread empties: it owns the socket.
        self._invoke_executor = ThreadPoolExecutor(
            max_workers=invoke_workers, thread_name_prefix="OrchestratorInvoke"
        )
        self._outbox: "queue.SimpleQueue[tuple[bytes, ServiceMessage]]" = (
            queue.SimpleQueue()
        )

        if not is_local_only(zmq_address):
            self.logger.warning(
                f"Command interface bound to {zmq_address}, which is reachable "
                "from other hosts. It performs no authentication: any client "
                "that reaches the port can run the allowed commands, including "
                "'shutdown' and, through 'invoke', every capability the agents "
                "declare, those with side effects too when 'invoke-control' is "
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

        The ``invoke`` pool stops taking work first; calls not started yet are
        cancelled, and replies not sent by then are discarded. A call still
        running is not waited for: the orchestrator fails the pending
        capability calls before stopping the interface, so its worker returns.

        Args:
            timeout: Maximum time to wait for handler thread to stop (seconds)
        """
        self._invoke_executor.shutdown(wait=False, cancel_futures=True)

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

        An ``invoke`` is not executed here: it is handed to the worker pool with
        the identity of the client, and answered once the call returns.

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
                self._dispatch_invoke(request_msg, request_id)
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

    def _execute(
        self,
        request_msg: ServiceMessage,
        request_id: Any,
        received_at: float | None = None,
    ) -> ServiceMessage:
        """
        Execute a command and return its response, errors included.

        Args:
            request_msg: The validated command request.
            request_id: Identifier of the request, echoed in an error response.
            received_at: Arrival time of an ``invoke``; None for the others.

        Returns:
            ServiceMessage: The response to send to the client.
        """
        try:
            if received_at is None:
                return self.command_handler.execute_command_msg(request_msg)
            return self.command_handler.execute_command_msg(
                request_msg, received_at=received_at
            )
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

    def _dispatch_invoke(self, request_msg: ServiceMessage, request_id: Any) -> None:
        """
        Hand an ``invoke`` to the worker pool, to be answered when it returns.

        Args:
            request_msg: The validated ``invoke`` request.
            request_id: Identifier of the request.
        """
        # Taken here, in the socket thread, not when a worker picks it up.
        received_at = time.time()
        identity = self.command_channel.last_identity
        if identity is None:
            raise RuntimeError("no client identity to answer the invoke to")
        try:
            self._invoke_executor.submit(
                self._run_invoke, identity, request_msg, request_id, received_at
            )
        except RuntimeError:
            # The pool is shut down: the interface is stopping.
            self.command_channel.send(
                "cli",
                ServiceMessage.create_command_response(
                    sender="orchestrator",
                    status="error",
                    error="command interface is stopping",
                    code=503,
                    request_id=request_id,
                ),
            )

    def _run_invoke(
        self,
        identity: bytes,
        request_msg: ServiceMessage,
        request_id: Any,
        received_at: float,
    ) -> None:
        """
        Execute an ``invoke`` in a worker thread and queue its reply.

        Args:
            identity: Identity of the client that sent the request.
            request_msg: The ``invoke`` request.
            request_id: Identifier of the request.
            received_at: ``time.time()`` when the socket thread received it.
        """
        response = self._execute(request_msg, request_id, received_at=received_at)
        self._outbox.put((identity, response))

    def _send_ready_replies(self) -> None:
        """
        Send the replies the workers queued; runs in the channel handler thread.
        """
        while True:
            try:
                identity, response_msg = self._outbox.get_nowait()
            except queue.Empty:
                return
            self.command_channel.send_to(identity, response_msg)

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
