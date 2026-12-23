import threading
from abc import abstractmethod, ABC
from typing import final, List, TypeAlias
import multiprocessing

from PyOrchestrate.core.agent.looping_agent import LoopingAgent, LoopingAgentConfig
from PyOrchestrate.core.base.exceptions import RecoverableException
from PyOrchestrate.utilities.periodic_timer import PeriodicTimer
from PyOrchestrate.core.utilities.validation import ValidationResult, ValidationSeverity


class PeriodicAgentConfig(LoopingAgentConfig):
    """
    Periodic agent configuration class.

    Attributes:
        execution_interval (float): The interval between two consecutive executions. Default is 1.
        delay_compensation (bool): Compensate the delay in the execution. Default is False.
        limit (int): The maximum number of iterations, defaults to -1 (infinite).
        logger (LoggerConfig): Logger configuration.

    Notes:
        Class attributes store default values for the configuration parameters. If you want to change the default
        values, you can override them in the derived class or pass them as arguments to the constructor.

        User-defined attributes follow the same pattern. They can be passed as arguments to the constructor or
        overridden in the derived class.

    Examples:
        Creating a custom configuration for a PeriodicAgent:

        >>> class PeriodicAgentConfig(PeriodicAgent.Config):
        ...     execution_interval = 1  # Default execution interval
        ...     delay_compensation = False  # Default delay compensation
        ...     limit = -1  # Default limit for the number of iterations

        >>> # Default configuration
        >>> default_periodic_config = PeriodicAgentConfig()

        >>> # Custom configuration
        >>> custom_periodic_config = PeriodicAgentConfig(
        ...     execution_interval=0.5,
        ...     delay_compensation=False,
        ...     limit=5
        ... )
    """

    execution_interval: float = 1
    """
    The interval between two consecutive executions.
    """
    delay_compensation: bool = False
    """
    Compensate the delay in the execution.
    """

    def __init__(
        self,
        execution_interval: float | None = None,
        delay_compensation: bool | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)

        if execution_interval is not None:
            self.execution_interval = execution_interval

        if delay_compensation is not None:
            self.delay_compensation = delay_compensation

    def validate(self) -> List[ValidationResult]:
        """
        Perform PeriodicAgent-specific validation.

        Returns:
            List[ValidationResult]: List of validation results.
        """
        results = super().validate()

        if self.execution_interval <= 0:
            results.append(
                ValidationResult(
                    field="execution_interval",
                    message="Execution interval must be greater than 0.",
                    severity=ValidationSeverity.CRITICAL,
                )
            )

        if not isinstance(self.delay_compensation, bool):
            results.append(
                ValidationResult(
                    field="delay_compensation",
                    message="Delay compensation must be a boolean.",
                    severity=ValidationSeverity.CRITICAL,
                )
            )

        return results


class PeriodicAgent(LoopingAgent):
    """
    Periodic agent class.

    This agent executes a process periodically, with a fixed interval.

    Notes:
        Derived classes must implement the `runner` method to define the logic to be executed. You can also implement the
        `setup` method to initialize some agent attributes before the cycle method (use super().setup()).

    Warnings:
        The `cycle` method must not be implemented in the derived class.

    """

    Config: TypeAlias = PeriodicAgentConfig

    def __init__(self, name: str | None = None, **kwargs):
        super().__init__(name=name, **kwargs)

        self.interval = self.config.execution_interval
        self.compensate_delay = self.config.delay_compensation
        # Created by setup(). Declared here so that reading `timer` before it
        # raises the error naming setup(), not an AttributeError on `_timer`.
        self._timer: PeriodicTimer | None = None

    def setup(self):
        super().setup()
        self.timer = PeriodicTimer(
            interval=self.interval,
            compensate_delay=self.compensate_delay,
        )

    @final
    def cycle(self):
        """
        @final

        Call `runner` once, then wait for the next execution or for a stop.

        Notes:
            A `RecoverableException` is logged at once and the wait still
            happens: a runner that keeps failing is retried every
            `execution_interval`, not in a tight loop.

        Warnings:
            Do not override this method.
        """
        try:
            self.runner()
        except RecoverableException as error:
            self._log_recoverable(error)
        self.timer.wait(self.control_events.stop_event)

    @abstractmethod
    def runner(self) -> None:
        """
        Here you have to implement the logic to be executed periodically.

        Notes:
            The base implementation does nothing, so calling `super().runner()`
            first, as every lifecycle hook does, is safe.
        """
        # Not `pass`: a type checker refuses `super().runner()` in an annotated
        # override when the abstract body is trivial (mypy's `safe-super`).
        return None

    def _info(self):
        super()._info()
        self.logger.debug(f"Config: execution_interval: {self.interval}")
        self.logger.debug(f"Config: delay_compensation: {self.compensate_delay}")

    @property
    def timer(self) -> PeriodicTimer:
        if not self._timer:
            raise RuntimeError(
                "Timer is not initialized. Did you forget to call setup()?"
            )

        return self._timer

    @timer.setter
    def timer(self, value):
        self._timer = value


class PeriodicProcessAgent(PeriodicAgent, multiprocessing.Process, ABC):
    """
    PeriodicProcessAgent class.

    This class provides a common interface for agents that execute a cycle method in a loop using a separate process.

    Args:
        PeriodicAgent (_type_): PeriodicAgent class.
        multiprocessing (_type_): multiprocessing module.
        ABC (_type_): Abstract base class.
    """

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new PeriodicProcessAgent.

        Args:
            name (str | None, optional): The name of the agent. Defaults to None.
        """
        multiprocessing.Process.__init__(self, name=name)
        PeriodicAgent.__init__(self, name=name, a_type="process", **kwargs)


class PeriodicThreadAgent(PeriodicAgent, threading.Thread, ABC):
    """
    PeriodicThreadAgent class.

    This class provides a common interface for agents that execute a cycle method in a loop using a separate thread.

    Args:
        PeriodicAgent (_type_): PeriodicAgent class.
        threading (_type_): threading module.
        ABC (_type_): Abstract base class.
    """

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new PeriodicThreadAgent.

        Args:
            name (str | None, optional): The name of the agent. Defaults to None.
        """
        threading.Thread.__init__(self, name=name, daemon=False)
        PeriodicAgent.__init__(self, name=name, a_type="thread", **kwargs)
