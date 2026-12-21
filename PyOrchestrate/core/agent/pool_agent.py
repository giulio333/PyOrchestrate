from abc import ABC
from typing import final, List, TypeAlias
import threading
import multiprocessing

from PyOrchestrate.core.agent.periodic_agent import PeriodicAgent
from PyOrchestrate.core.orchestrator.orchestrator import (
    Orchestrator,
    OrchestratorConfig,
)
from PyOrchestrate.core.workloads.config_map import ConfigMapSpec
from PyOrchestrate.core.workloads.spec import WorkloadSpec
from PyOrchestrate.core.utilities.validation import ValidationResult, ValidationSeverity


class PoolAgentConfig(PeriodicAgent.Config):
    """Configuration for an agent that supervises child workloads."""

    workloads: list[WorkloadSpec] | None = None
    orchestrator_config: OrchestratorConfig | None = None
    config_maps: tuple[ConfigMapSpec, ...] = ()

    def __init__(
        self,
        workloads: list[WorkloadSpec] | None = None,
        orchestrator_config: OrchestratorConfig | None = None,
        config_maps: tuple[ConfigMapSpec, ...] | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        if workloads is not None:
            self.workloads = workloads
        if orchestrator_config is not None:
            self.orchestrator_config = orchestrator_config
        if config_maps is not None:
            self.config_maps = config_maps

    def validate(self) -> List[ValidationResult]:
        """
        Implementation of specific validation for PoolAgent.

        Returns:
            List[ValidationResult]: List of validation results.
        """
        results = super().validate()

        # Check if there are agents to register
        if not hasattr(self, "workloads") or not self.workloads:
            results.append(
                ValidationResult(
                    field="workloads",
                    message="No child workloads to apply.",
                    severity=ValidationSeverity.WARNING,
                )
            )

        if self.orchestrator_config is not None and not isinstance(
            self.orchestrator_config, OrchestratorConfig
        ):
            results.append(
                ValidationResult(
                    field="orchestrator_config",
                    message="orchestrator_config must be an OrchestratorConfig instance.",
                    severity=ValidationSeverity.ERROR,
                )
            )

        return results


class PoolAgent(PeriodicAgent):
    """
    Pool agent class.

    This agent is an orchestrator of BaseThreadAgent instances.
    """

    Config: TypeAlias = PoolAgentConfig

    def __init__(self, name: str | None = None, **kwargs):
        super().__init__(name=name, **kwargs)

        self.timer = None
        self.interval = self.config.execution_interval
        self.compensate_delay = self.config.delay_compensation

        self._orchestrator: Orchestrator | None = None

    def setup(self):
        """
        Set up the PoolAgent.

        Notes:
            The inner engine publishes its ConfigMaps before applying child
            workloads and arming automatic exit in STOP_ON_EMPTY mode.

            The inner orchestrator is built from ``config.orchestrator_config``. Without
            one, the command interface is disabled: its default address is the same the
            parent orchestrator already binds, and every pool would die on startup with
            "Address already in use".

        Warnings:
            You can override this method to add custom setup logic but remember to call super().setup() to ensure the
            agent is correctly initialized.
        """
        super().setup()

        self._orchestrator = Orchestrator(
            name=self.name,
            config=self.config.orchestrator_config
            or OrchestratorConfig(enable_command_interface=False),
        )

        self.orchestrator.start()
        for config_map in self.config.config_maps:
            self.orchestrator.apply_config_map(config_map)
        for spec in self.config.workloads or ():
            self.orchestrator.apply(spec)
        self.orchestrator._arm_auto_exit()

    @final
    def runner(self):
        """Run pool hooks until the inner engine closes admissions."""
        self.pre_runner()
        if self.orchestrator._controller.closed.is_set():
            self._execution_completed = True
            self.stop()
            return
        self.post_runner()

    def on_close(self):
        """
        Shut the inner orchestrator down when the pool itself is closing.

        Notes:
            `setup()` starts an orchestrator of its own; nothing used to stop
            it. A pool that reached its limit, or was stopped from the outside,
            therefore left its agents running: for a `PoolThreadAgent` they are
            non-daemon threads in the same process, so they outlived the whole
            application, and the inner message router, event executor and
            message queue were never released either.

        Warnings:
            When overriding, call `super().on_close()` or the pool's agents are
            left behind.
        """
        super().on_close()

        if self._orchestrator is None:
            # setup() never got far enough to build one.
            return

        survivors = self._orchestrator.shutdown()
        if survivors:
            self.logger.critical(
                f"Pool agents still alive after shutdown: {', '.join(survivors)}"
            )

    def pre_runner(self):
        """
        @template

        Run before the runner method.
        """
        pass

    def post_runner(self):
        """
        @template

        Run after the runner method.
        """
        pass

    @property
    def orchestrator(self) -> Orchestrator:
        if self._orchestrator is None:
            raise RuntimeError("Orchestrator is not initialized")
        return self._orchestrator

    def _info(self):
        super()._info()
        self.logger.debug(f"Config: workloads: {self.config.workloads}")
        self.logger.debug(
            f"Config: orchestrator_config: {self.config.orchestrator_config}"
        )


class PoolProcessAgent(PoolAgent, multiprocessing.Process, ABC):
    """
    PoolProcessAgent class.

    This class provides a common interface for agents that execute a cycle method in a loop using a separate process.

    Args:
        PoolAgent (_type_): PoolAgent class.
        multiprocessing (_type_): multiprocessing module.
        ABC (_type_): Abstract base class.
    """

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new PoolProcessAgent.

        Args:
            name (str | None, optional): The name of the agent. Defaults to None.
        """
        multiprocessing.Process.__init__(self, name=name)
        PoolAgent.__init__(self, name=name, a_type="process", **kwargs)


class PoolThreadAgent(PoolAgent, threading.Thread, ABC):
    """
    PoolThreadAgent class.
    This class provides a common interface for agents that execute a cycle method in a loop using a separate thread.

    Args:
        PoolAgent (_type_): PoolAgent class.
        threading (_type_): threading module.
        ABC (_type_): Abstract base class.
    """

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new PoolThreadAgent.

        Args:
            name (str | None, optional): The name of the agent. Defaults to None.
        """
        threading.Thread.__init__(self, name=name, daemon=False)
        PoolAgent.__init__(self, name=name, a_type="thread", **kwargs)
