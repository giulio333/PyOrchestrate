from abc import ABC
from typing import final, TypeAlias
import threading
import multiprocessing

from PyOrchestrate.core.agent.periodic_agent import PeriodicAgent
from PyOrchestrate.core.orchestrator.orchestrator import (
    Orchestrator,
    OrchestratorConfig,
)
from PyOrchestrate.core.workloads.config_map import ConfigMapSpec
from PyOrchestrate.core.workloads.dependencies import find_cycle
from PyOrchestrate.core.workloads.spec import (
    DeploymentSpec,
    JobSpec,
    WorkloadSpec,
)
from PyOrchestrate.core.utilities.validation import check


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

    @check("workloads", "No child workloads to apply.", severity="warning")
    def _has_child_workloads(self) -> bool:
        return bool(getattr(self, "workloads", ()))

    def _dependencies(self) -> dict[str, tuple[str, ...]]:
        # What is no valid spec is refused when it is applied, with a reason.
        return {
            spec.name: spec.depends_on
            for spec in self.workloads or ()
            if isinstance(spec, (DeploymentSpec, JobSpec))
            and isinstance(spec.depends_on, tuple)
        }

    @check("workloads", "A depends_on names a workload that is not in the pool.")
    def _dependencies_are_in_the_pool(self) -> bool:
        graph = self._dependencies()
        return all(needed in graph for names in graph.values() for needed in names)

    @check("workloads", "The depends_on of the workloads form a cycle.")
    def _dependencies_form_no_cycle(self) -> bool:
        graph = self._dependencies()
        return all(find_cycle(name, graph) is None for name in graph)

    @check(
        "orchestrator_config",
        "orchestrator_config must be an OrchestratorConfig instance.",
    )
    def _orchestrator_config_has_expected_type(self) -> bool:
        return self.orchestrator_config is None or isinstance(
            self.orchestrator_config, OrchestratorConfig
        )


class PoolAgent(PeriodicAgent):
    """
    Pool agent class.

    This agent supervises the workloads of its config through an orchestrator of its own.
    """

    Config: TypeAlias = PoolAgentConfig

    def __init__(self, name: str | None = None, **kwargs):
        super().__init__(name=name, **kwargs)

        self._orchestrator: Orchestrator | None = None
        self._pyorchestrate_closed = False

    def _pyorchestrate_open(self) -> None:
        """
        Start the inner orchestrator, with the child workloads.

        Notes:
            The inner engine publishes its ConfigMaps before applying child
            workloads and arming automatic exit in STOP_ON_EMPTY mode.

            The inner orchestrator is built from ``config.orchestrator_config``. Without
            one, the command interface is disabled: its default address is the same the
            parent orchestrator already binds, and every pool would die on startup with
            "Address already in use".
        """
        super()._pyorchestrate_open()
        if self._orchestrator is not None:
            return

        self._orchestrator = Orchestrator(
            name=self.name,
            config=self.config.orchestrator_config
            or OrchestratorConfig(enable_command_interface=False),
        )

        if self._pyorchestrate_logs is not None:
            self.orchestrator._send_logs_with(self._pyorchestrate_logs)
        self.orchestrator.start()
        for config_map in self.config.config_maps:
            self.orchestrator.apply_config_map(config_map)
        for spec in self.config.workloads or ():
            self.orchestrator._apply(spec)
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

    def _pyorchestrate_close(self) -> None:
        """
        Shut the inner orchestrator down when the pool itself is closing.

        Notes:
            `setup()` starts an orchestrator of its own; nothing used to stop
            it. A pool that reached its limit, or was stopped from the outside,
            therefore left its agents running: for a `PoolThreadAgent` they are
            non-daemon threads in the same process, so they outlived the whole
            application, and the inner message router, event executor and
            sockets were never released either.
        """
        super()._pyorchestrate_close()

        if self._orchestrator is None or self._pyorchestrate_closed:
            # setup() never got far enough to build one, or on_close() did it.
            return
        self._pyorchestrate_closed = True

        try:
            survivors = self._orchestrator.shutdown()
        finally:
            # The inner orchestrator normally shares the pool's file.
            self._orchestrator._release_log_file()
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
        """The inner orchestrator, from `setup()` on."""
        if self._pyorchestrate_in_setup:
            self._pyorchestrate_open()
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
