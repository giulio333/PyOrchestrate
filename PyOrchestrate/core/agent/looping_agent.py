from abc import abstractmethod, ABC
from typing import final, List, TypeAlias
import multiprocessing
import threading
import time

from PyOrchestrate.core.base.exceptions import (
    RecoverableException,
)
from PyOrchestrate.core.agent.base_agent import BaseAgent
from PyOrchestrate.core.utilities.validation import ValidationResult, ValidationSeverity


class LoopingAgentConfig(BaseAgent.Config):
    """
    Looping agent configuration class.

    Class attributes store default values for configuration parameters. These values can be
    overridden either in derived classes or through constructor arguments.

    User-defined attributes follow the same pattern, they can be set via constructor
    arguments or overridden in derived classes.

    Attributes:
        limit (int): The maximum number of iterations, defaults to -1 (infinite).
        min_interval (float): The minimum time, in seconds, between the start of a
            cycle and the start of the next one. Defaults to 0 (no wait).
        logger_config (LoggerConfig): Logger configuration.

    Examples:
        Creating a custom configuration for a ChatAgent:

        >>> class ChatAgentConfig(LoopingAgent.Config):
        ...     limit: int = 10               # Default limit for the number of iterations
        ...     model_name = "gpt-3.5-turbo"  # Default model name
        ...     max_tokens = 1000             # Default maximum tokens per request
        ...     temperature = 0.7             # Default temperature for sampling

        >>> # Create Default configuration
        >>> default_chat_config = ChatAgentConfig()

        >>> # Create Custom configuration
        >>> custom_chat_config = ChatAgentConfig(
        ...     limit=5,
        ...     model_name="gpt-4",
        ...     max_tokens=2000,
        ...     temperature=0.9
        ... )
    """

    limit: int = -1
    """
    The maximum number of iterations, defaults to -1 (infinite).
    """

    min_interval: float = 0
    """
    The minimum time, in seconds, between the start of a cycle and the start of the
    next one. A cycle that lasts longer is followed at once by the next. Defaults to
    0 (no wait).
    """

    def __init__(
        self,
        limit: int | None = None,
        min_interval: float | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)

        if limit is not None:
            self.limit = limit

        if min_interval is not None:
            self.min_interval = min_interval

    def validate(self) -> List[ValidationResult]:
        """
        Perform LoopingAgent-specific validation.

        Returns:
            List[ValidationResult]: List of validation results.
        """
        results = super().validate()

        if self.limit < -1:
            results.append(
                ValidationResult(
                    field="limit",
                    message="Limit must be greater than or equal to -1.",
                    severity=ValidationSeverity.CRITICAL,
                )
            )

        if self.min_interval < 0:
            results.append(
                ValidationResult(
                    field="min_interval",
                    message="Minimum interval must be greater than or equal to 0.",
                    severity=ValidationSeverity.CRITICAL,
                )
            )

        return results


class LoopingAgent(BaseAgent):
    """
    LoopingAgent class.

    This class provides a common interface for agents that execute a cycle method in a loop.

    Each agent manages two types of events:

    - state_events: For managing the agent's internal state
    - control_events: For handling external commands

    Warnings:
        When overriding methods, always call the parent implementation using super().

    Notes:
        Derived classes must implement the `cycle` method to define their core logic.
        The `setup` method can be optionally overridden to perform initialization
        before the execution cycle begins.

    Attributes:
        state_events (StateEvents): Events for internal state management.
        control_events (ControlEvents): Events for external command handling.

    """

    Config: TypeAlias = LoopingAgentConfig

    def __init__(self, name: str | None = None, **kwargs):
        super().__init__(name=name, **kwargs)

    @final
    def execute(self) -> None:
        """
        @final

        Execute the agent cycle method in a loop.

        If the limit is set, the loop will stop after reaching that, otherwise it will run indefinitely.
        Cycles shorter than `min_interval` are followed by a wait, which a stop interrupts.

        Warnings:
            Do not override this method.

        Notes:
            This method is a wrapper around the `safe_cycle` method that runs the agent's cycle logic in a loop.
            It is used to ensure that the agent continues running even if well wknown exceptions are raised.
        """
        super().execute()

        # without limit
        if self.config.limit == -1:
            while not self.control_events.stop_event.is_set():
                started = time.monotonic()
                self.safe_cycle()
                self._wait_min_interval(started)

        # with limit
        else:
            limit_reached = True
            for remaining in reversed(range(self.config.limit)):
                if self.control_events.stop_event.is_set():
                    limit_reached = False
                    break
                started = time.monotonic()
                self.safe_cycle()
                if remaining:
                    self._wait_min_interval(started)

            if limit_reached:
                self._execution_completed = True
                self.logger.debug(f"Reached limit ({self.config.limit}).")

    @property
    def _min_interval(self) -> float:
        # A Config that does not extend the one of the template may lack it.
        return getattr(self.config, "min_interval", LoopingAgentConfig.min_interval)

    def _wait_min_interval(self, started: float) -> None:
        """Wait for what is left of `min_interval`, or for a stop."""
        left = self._min_interval - (time.monotonic() - started)
        if left > 0:
            self.control_events.stop_event.wait(left)

    @final
    def safe_cycle(self) -> None:
        """
        @final

        Execute the agent's cycle logic to be executed in each iteration of
        the loop in a try-except block.

        Warning:
            Do not override this method.

        Notes:
            This method is a wrapper around the `cycle` method that catches exceptions and logs them.
            It is used to ensure that the agent continues running even if an exception is raised.
            If a `RecoverableException` is raised, it will be logged as an error and the agent will continue.
            A `NonRecoverableException` propagates to the runtime and fails the attempt.

        Returns:
            None
        """
        try:
            self.cycle()
        except RecoverableException as error:
            self._log_recoverable(error)

    def _log_recoverable(self, error: RecoverableException) -> None:
        self.logger.error(f"Recoverable error: {error}")

    @abstractmethod
    def cycle(self) -> None:
        """
        @abstractmethod

        Define the agent's cycle logic to be executed in each iteration of the loop.

        Warnings:
            This method must be implemented in derived classes.

        Notes:
            This method must be implemented in derived classes. The base
            implementation does nothing, so calling `super().cycle()` first, as
            every lifecycle hook does, is safe.

        Returns:
            None
        """
        # Not a bare docstring: a type checker refuses `super().cycle()` in an
        # annotated override when the abstract body is trivial (mypy's
        # `safe-super`).
        return None

    def _info(self) -> None:
        """
        Logs the agent's configuration.

        Warnings:
            This method must be implemented in derived classes.

        Returns:
            None
        """
        super()._info()
        self.logger.debug(f"Config: limit: {self.config.limit}")
        self.logger.debug(f"Config: min_interval: {self._min_interval}")


class LoopingProcessAgent(LoopingAgent, multiprocessing.Process, ABC):
    """
    LoopingProcessAgent class.

    This class provides a common interface for agents that execute a cycle method in a loop using a separate process.

    Args:
        LoopingAgent (_type_): LoopingAgent class.
        multiprocessing (_type_): multiprocessing module.
        ABC (_type_): ABC module.
    """

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new LoopingProcessAgent.

        Args:
            name (str): The agent's name. Defaults to None.
        """
        multiprocessing.Process.__init__(self, name=name)
        LoopingAgent.__init__(self, name=name, a_type="process", **kwargs)


class LoopingThreadAgent(LoopingAgent, threading.Thread, ABC):
    """
    LoopingThreadAgent class.

    This class provides a common interface for agents that execute a cycle method in a loop using a separate thread.

    Args:
        LoopingAgent (_type_): LoopingAgent class.
        threading (_type_): threading module.
        ABC (_type_): ABC module.
    """

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new LoopingThreadAgent.

        Args:
            name (str): The agent's name. Defaults to None.
        """
        threading.Thread.__init__(self, name=name, daemon=False)
        LoopingAgent.__init__(self, name=name, a_type="thread", **kwargs)
