import math
import multiprocessing
import threading
import time
from abc import ABC, abstractmethod
from typing import Generic, TypeAlias, TypeVar, final

from PyOrchestrate.core.agent.base_agent import BaseAgent
from PyOrchestrate.core.base.exceptions import NonRecoverableException
from PyOrchestrate.core.capabilities.errors import AgentStoppingError
from PyOrchestrate.core.utilities.validation import check

MessageT = TypeVar("MessageT")
"""What `receive()` returns and `handle()` takes."""


class ConsumerAgentConfig(BaseAgent.Config):
    """
    Consumer agent configuration class.

    Class attributes store default values for configuration parameters. These values can be
    overridden either in derived classes or through constructor arguments.

    Attributes:
        receive_timeout (float): The time, in seconds, passed to `receive()`. It is also
            how long the agent may take to notice that it is asked to stop. Defaults to 0.5.
        limit (int): The number of messages after which the agent ends, handled or failed.
            Defaults to -1 (infinite).
        logger_config (LoggerConfig): Logger configuration.
    """

    receive_timeout: float = 0.5
    """
    The time, in seconds, passed to `receive()`. It is also how long the agent may take to
    notice that it is asked to stop. Defaults to 0.5.
    """

    limit: int = -1
    """
    The number of messages after which the agent ends, handled or failed. A wait that ends
    without a message does not count. Defaults to -1 (infinite).
    """

    def __init__(
        self,
        receive_timeout: float | None = None,
        limit: int | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)

        if receive_timeout is not None:
            self.receive_timeout = receive_timeout

        if limit is not None:
            self.limit = limit

    @check(
        "receive_timeout",
        "Receive timeout must be a finite number greater than 0.",
        severity="critical",
    )
    def _receive_timeout_in_range(self) -> bool:
        # With 0 the agent would look at its source without a pause.
        return 0 < self.receive_timeout < math.inf

    @check("limit", "Limit must be greater than or equal to -1.", severity="critical")
    def _limit_in_range(self) -> bool:
        return self.limit >= -1


class ConsumerAgent(BaseAgent, Generic[MessageT]):
    """
    An agent that waits for a message, handles it, and waits for the next one.

    Derived classes implement `receive()`, which waits for a message for a limited time,
    and `handle()`, which does the work. The agent looks at whether it has to stop between
    one message and the next, so it finishes the one it has.

    An exception in `handle()` does not stop the agent: it is logged, and the agent goes on
    with the next message. A source that has to be told how a message ended can implement
    `done()` and `failed()`.

    Messages are handled one at a time. To handle more at once, run more replicas.

    Example:
        ```python
        from PyOrchestrate.agent import ConsumerProcessAgent
        from PyOrchestrate.plugins import SocketType, ZeroMQPushPull


        class Worker(ConsumerProcessAgent[bytes]):
            class Plugin(ConsumerProcessAgent.Plugin):
                zmq = ZeroMQPushPull("tcp://127.0.0.1:5560", SocketType.PULL)

            plugin: Plugin

            def receive(self, timeout: float) -> bytes | None:
                return self.plugin.zmq.recv(timeout=timeout)

            def handle(self, message: bytes) -> None:
                self.logger.info(f"Received {message!r}")
        ```
    """

    Config: TypeAlias = ConsumerAgentConfig

    def __init__(self, name: str | None = None, **kwargs):
        super().__init__(name=name, **kwargs)

    @final
    def execute(self) -> None:
        """
        @final

        Receive the messages and handle them, until a stop or until `limit`.

        Warnings:
            Do not override this method.

        Notes:
            An exception raised by `receive()`, `done()` or `failed()` ends the loop and
            fails the attempt: the source is broken. One raised by `handle()` does not,
            unless it is a `NonRecoverableException`.
        """
        super().execute()

        limit = self.config.limit
        taken = 0
        while taken != limit:
            if self.control_events.stop_event.is_set():
                return
            started = time.monotonic()
            message = self.receive(self.config.receive_timeout)
            if message is None:
                self._pyorchestrate_wait(started)
            else:
                self._pyorchestrate_handle(message)
                taken += 1

        self._execution_completed = True
        self.logger.debug(f"Reached limit ({limit}).")

    # Names that an agent would not choose for methods of its own.
    def _pyorchestrate_wait(self, started: float) -> None:
        """Wait for what `receive()` left of its time, or for a stop."""
        left = self.config.receive_timeout - (time.monotonic() - started)
        if left > 0:
            self.control_events.stop_event.wait(left)

    def _pyorchestrate_handle(self, message: MessageT) -> None:
        """Handle a message and tell the source how it ended."""
        try:
            self.handle(message)
        except NonRecoverableException as error:
            self.failed(message, error)
            raise
        except AgentStoppingError as error:
            # It may come before the event of the stop. To go on would take messages that
            # fail in the same way.
            self.logger.warning(f"[{self.name}] Message not handled: {error}")
            self.failed(message, error)
            raise
        except Exception as error:
            self.logger.exception(
                f"[{self.name}] Message not handled: {type(error).__name__}: {error}"
            )
            self.failed(message, error)
        else:
            self.done(message)

    @abstractmethod
    def receive(self, timeout: float) -> MessageT | None:
        """
        @abstractmethod

        Wait for a message, and return it.

        Notes:
            A source with nothing to wait on, such as a folder, can look and return at
            once: the agent waits for the rest of the time, and a stop interrupts it.
            One that waits for longer than `timeout` delays the stop of the agent.

            An exception fails the attempt.

        Args:
            timeout: The most seconds to wait, `Config.receive_timeout`.

        Returns:
            The message, or None if none has arrived. Only None means that: an empty
            message is a message.
        """
        # Not a bare docstring: see `LoopingAgent.cycle`.
        return None

    @abstractmethod
    def handle(self, message: MessageT) -> None:
        """
        @abstractmethod

        Do the work that a message asks for.

        Notes:
            An exception is logged with its traceback, `failed()` is called, and the agent
            goes on with the next message. A `NonRecoverableException` also ends the agent:
            the attempt fails, and a Job does not try again.

            A stop does not interrupt it, but at shutdown the orchestrator ends a process
            that has not stopped within `agent_stop_timeout`: `done()`, `failed()` and
            `on_close()` do not run then. A long one can look at `self.stopping`.

        Args:
            message: What `receive()` returned.
        """
        return None

    def done(self, message: MessageT) -> None:
        """
        Called after `handle()` has returned.

        Notes:
            It does nothing. Override it if the source has to know that the message was
            handled. An exception fails the attempt.

        Args:
            message: The message handled.
        """

    def failed(self, message: MessageT, error: Exception) -> None:
        """
        Called after `handle()` has raised an exception, already logged.

        Notes:
            It does nothing. Override it if the source has to know that the message was
            not handled. An exception fails the attempt.

            When a stop ends a `call_service()` that `handle()` was waiting for, `error`
            is a `CapabilityError` whose `interrupted` is true: nothing is wrong with the
            message.

        Args:
            message: The message that was not handled.
            error: What `handle()` raised.
        """

    def _info(self) -> None:
        super()._info()
        self.logger.debug(f"Config: receive_timeout: {self.config.receive_timeout}")
        self.logger.debug(f"Config: limit: {self.config.limit}")


class ConsumerProcessAgent(ConsumerAgent[MessageT], multiprocessing.Process, ABC):
    """A `ConsumerAgent` that runs in a process of its own."""

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new ConsumerProcessAgent.

        Args:
            name (str): The agent's name. Defaults to None.
        """
        multiprocessing.Process.__init__(self, name=name)
        ConsumerAgent.__init__(self, name=name, a_type="process", **kwargs)


class ConsumerThreadAgent(ConsumerAgent[MessageT], threading.Thread, ABC):
    """A `ConsumerAgent` that runs in a thread."""

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new ConsumerThreadAgent.

        Args:
            name (str): The agent's name. Defaults to None.
        """
        threading.Thread.__init__(self, name=name, daemon=False)
        ConsumerAgent.__init__(self, name=name, a_type="thread", **kwargs)
