import atexit
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
import json
import math
import sys
import time
from threading import TIMEOUT_MAX, Event, Lock, RLock, Thread
from typing import TYPE_CHECKING, List, Optional, Self, TypeAlias
from enum import Enum
from uuid import uuid4

from loguru import logger
import zmq

from PyOrchestrate._install import install_command
from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.logs.collector import LogCollector
from PyOrchestrate.core.logs.line import LogSource
from PyOrchestrate.core.logs.outlet import AgentLogs, LogTarget, tell_ended
from PyOrchestrate.core.logs.store import MemoryLogStore
from PyOrchestrate.core.workloads.config_map import (
    ConfigMapSnapshot,
    ConfigMapSpec,
    prepare_config_map,
    prepared_maps,
)
from PyOrchestrate.core.workloads.controller import WorkloadController
from PyOrchestrate.core.workloads.state import WorkloadRef
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.workloads.spec import (
    PreparedSpec,
    TemplateRevision,
    WorkloadSpec,
    prepare_spec,
    validate_count,
)
from PyOrchestrate.core.workloads.state import WorkloadSnapshot
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.orchestrator.reported_states import (
    ReportedState,
    ReportedStates,
)
from PyOrchestrate.core.orchestrator.resources import Resources
from PyOrchestrate.core.orchestrator.runtime_monitor import TerminalAttempt
from PyOrchestrate.core.orchestrator.memory import (
    AgentEntry,
    OMemory,
    _runs_in_a_thread,
)
from PyOrchestrate.core.orchestrator.lifecycle_manager import AgentLifecycleManager
from PyOrchestrate.core.orchestrator.worker_pool import WorkerPoolScheduler
from PyOrchestrate.core.orchestrator.message_router import MessageRouter
from PyOrchestrate.core.orchestrator.capability_broker import CapabilityBroker
from PyOrchestrate.core.orchestrator.event_bus import OrchestratorEventBus
from PyOrchestrate.core.orchestrator.command_interface import CommandInterface
from PyOrchestrate.core.orchestrator.event_store import (
    CAPABILITY_INVOKED,
    MIN_PAYLOAD_BYTES,
    BucketRingStore,
    EventStore,
    RingBufferStore,
)
from PyOrchestrate.core.permissions import CLIENTS, AllowedCommands, ClientPermissions
from PyOrchestrate.core.utilities.event import OrchestratorEvent
from PyOrchestrate.core.utilities.validation import check

from PyOrchestrate.core.base.base import BaseClass
from PyOrchestrate.core.utilities.agent_line import AgentHub
from PyOrchestrate.core.plugins.plugin_manager import PluginManager
from PyOrchestrate.core.plugins.heartbeat import (
    OrchestratorHeartbeatPlugin,
)

from PyOrchestrate.web_interface.gateway_routes import (
    GatewayConfig,
    RouteSpec,
    as_tuple,
)

if TYPE_CHECKING:
    from PyOrchestrate.manifest.runtime import ManifestRuntime
    from PyOrchestrate.web_interface.gateway_server import GatewayServer


_SHUTDOWN_CHECK_INTERVAL = 0.05
"""Seconds between two checks of the agents, at most, once admissions are closed."""
_CTRL_C_CHECK_INTERVAL = 0.2 if sys.platform == "win32" else None
"""Seconds that `join()` waits at a time: Windows notices Ctrl+C only between two waits."""


class RunMode(Enum):
    """
    Execution mode for the Orchestrator main loop.

    **When to use STOP_ON_EMPTY:**
    - Batch processing jobs with defined end
    - ETL pipelines
    - One-time data migrations
    - Testing scenarios

    **When to use DAEMON:**
    - Web servers and APIs
    - Continuous monitoring systems
    - Event-driven architectures
    - Long-running services requiring CLI control

    **Important:** DAEMON mode requires explicit shutdown via CLI
    command 'shutdown' or programmatic call to stop().
    """

    STOP_ON_EMPTY = "stop_on_empty"
    """Stop when all agents finished"""
    DAEMON = "daemon"
    """Keep running until explicitly shutdown"""


class OrchestratorConfig(BaseClass.Config):
    """
    Orchestrator configuration class.

    Attributes:
        check_interval (float): Seconds between two checks for agents that have ended. Defaults to 0.05.
        max_workers (int): The maximum number of workers that can run concurrently. Defaults to 5.
        agent_start_timeout (float): Startup budget in seconds, including construction and acknowledgement. Defaults to 30.0.
        agent_stop_timeout (float): Maximum time in seconds to wait for agents to terminate during shutdown. A process agent has the same time to stop when the orchestrator dies. Defaults to 10.0.
        min_ready_time (float): Seconds a replica must stay ready before a rollout replaces the next one. Defaults to 3.0.
        enable_command_interface (bool): Enable external command interface via ZeroMQ over TCP. Defaults to True.
        command_zmq_address (str): ZeroMQ address for external commands. Defaults to
            ``"tcp://127.0.0.1:5555"``, which is reachable from this machine only.
        gateway (GatewayConfig | None): Optional HTTP gateway listener and Routes. Defaults to None.
        logger (LoggerConfig): Logger configuration.
        run_mode (RunMode): Required lifecycle policy. Defaults to RunMode.STOP_ON_EMPTY.
        history_max_events (int): Maximum number of events to store in history (ring buffer size). Defaults to 5000.
        history_max_calls (int): Maximum number of calls to the Services to store in history, apart from the other events. 0 records none. Defaults to 5000.
        history_payload_bytes (int): Maximum bytes of each value in the data of an event; a longer one is cut
            and ends in "...". At least 7. Defaults to 256.
        service_max_pending (int): Service calls one agent may have in progress or
            waiting for a replica at once; beyond it a call is refused with 429. For
            ``invoke`` it counts the calls of one kind of client to one Service.
            Defaults to 16.
        logs_collect_level (str): Lowest level collected of what the agents write with their
            logger. Defaults to "DEBUG".
        logs_lines_per_agent (int): Lines kept in memory of each agent. Defaults to 1000.
    """

    check_interval: float = 0.05
    """Seconds between two checks for agents that have ended.

    What follows the end of an agent waits for the next check: its worker slot, a
    retry, the next step of a rollout, the workloads that depend on it, ``join()``, and
    ``wait()`` on a Job. ``shutdown()`` does not wait for it.
    """
    max_workers: int = 5
    """The maximum number of workers that can run concurrently."""
    agent_start_timeout: float = 30.0
    """Startup budget in seconds, including construction and acknowledgement. Defaults to 30.0."""
    agent_stop_timeout: float = 10.0
    """Maximum time in seconds to wait for agents to terminate during shutdown."""
    min_ready_time: float = 3.0
    """Seconds a replica must stay ready before a rollout replaces the next one.

    An agent is ready once its ``setup`` returns. The wait catches settings that
    make it fail right after, in ``execute``, ``cycle`` or ``runner``.
    """
    enable_command_interface: bool = True
    """Enable external command interface via ZeroMQ."""
    command_zmq_address: str = "tcp://127.0.0.1:5555"
    """ZeroMQ address for external commands.

    Bound to loopback, so only this machine can reach it. The interface
    authenticates nothing: any client that reaches the port can run every
    command in ``allowed_commands``, ``shutdown`` included. Binding it
    somewhere reachable -- ``"tcp://*:5555"`` for every interface -- is a
    deliberate choice, and one the orchestrator logs a warning for.
    """
    allowed_commands: AllowedCommands = None
    """What the clients of the command interface may do.

    The name of a preset or a set of commands, or a dictionary with one of them for each
    client, as in ``{"cli": "development", "console": "production"}``. The clients are
    ``cli``, which the scripts of the user count as, ``console`` and ``mcp``. None allows
    everything to ``cli``, which also happens when a dictionary leaves it out.

    The console and the MCP server change something only if they are named. Otherwise
    they have what ``cli`` has, without the commands that change something.
    """
    run_mode: RunMode = RunMode.STOP_ON_EMPTY
    """Execution mode for the orchestrator. Defaults to RunMode.STOP_ON_EMPTY."""
    history_max_events: int = 5000
    """Maximum number of events to store in history (ring buffer size)."""
    history_max_calls: int = 5000
    """Maximum number of calls to the Services to store in history; 0 records none."""
    history_payload_bytes: int = 256
    """Maximum bytes of each value in the data of an event, as UTF-8.

    A longer value is cut between two characters and ends in ``...``. The least is 7:
    the longest character and the three dots.
    """
    service_max_pending: int = 16
    """Service calls one agent may have in progress or waiting at once; beyond it, 429."""
    logs_collect_level: str = "DEBUG"
    """Lowest level collected of what the agents write with their logger.

    A loguru level name. An agent whose own level is higher sends less. Nothing is
    collected unless the command interface is enabled and allows ``logs``.
    """
    logs_lines_per_agent: int = 1000
    """Lines kept in memory of each agent. Its last 100 errors are kept besides."""

    gateway: GatewayConfig | None = None
    """Optional embedded HTTP gateway. None keeps the listener disabled."""

    def __init__(
        self,
        check_interval: float | None = None,
        max_workers: int | None = None,
        agent_start_timeout: float | None = None,
        agent_stop_timeout: float | None = None,
        enable_command_interface: bool | None = None,
        command_zmq_address: str | None = None,
        allowed_commands: AllowedCommands = None,
        run_mode: RunMode | None = None,
        history_max_events: int | None = None,
        history_max_calls: int | None = None,
        history_payload_bytes: int | None = None,
        gateway: GatewayConfig | None = None,
        min_ready_time: float | None = None,
        service_max_pending: int | None = None,
        logs_collect_level: str | None = None,
        logs_lines_per_agent: int | None = None,
        **kwargs,
    ):
        """
        Initialize the OrchestratorConfig.

        Args:
            check_interval (float | None, optional): Seconds between two checks for agents that have ended.
                Defaults to None, which keeps 0.05.
            max_workers (int | None, optional): The maximum number of workers that can run concurrently. Defaults to None.
            agent_start_timeout (float | None, optional): Maximum time in seconds to wait for an agent to start. Defaults to None.
            agent_stop_timeout (float | None, optional): Maximum time in seconds to wait for agents to terminate during shutdown. Defaults to None.
            enable_command_interface (bool | None, optional): Enable external command interface via ZeroMQ. Defaults to None.
            command_zmq_address (str | None, optional): ZeroMQ address for external commands. Defaults to None,
                which keeps the local-only ``"tcp://127.0.0.1:5555"``.
            allowed_commands (AllowedCommands, optional): A preset name or a set of commands, or a dictionary
                with one for each client. Creating the orchestrator raises ValueError for a client, a preset
                or a command that does not exist. Defaults to None, which allows everything to the CLI.
            run_mode (RunMode | None, optional): Execution mode for the orchestrator. If None, defaults to RunMode.STOP_ON_EMPTY
                (stops when all agents finish).
            history_max_events (int | None, optional): Maximum number of events to store in history (ring buffer size). Defaults to None.
            history_max_calls (int | None, optional): Maximum number of calls to the Services to store in history; 0 records none
            history_payload_bytes (int | None, optional): Maximum bytes of each value in the data of an event,
                at least 7. Defaults to None, which keeps 256.
            gateway (GatewayConfig | None, optional): Embedded HTTP listener and Routes.
            min_ready_time (float | None, optional): Seconds a replica must stay ready before a
                rollout replaces the next one. Defaults to None, which keeps 3.0.
            service_max_pending (int | None, optional): Service calls one agent may have in
                progress or waiting for a replica at once. Defaults to None, which keeps 16.
            logs_collect_level (str | None, optional): Lowest level collected of what the agents write.
                Defaults to None, which keeps "DEBUG".
            logs_lines_per_agent (int | None, optional): Lines kept in memory of each agent.
                Defaults to None, which keeps 1000.
        """
        super().__init__(**kwargs)

        if check_interval is not None:
            self.check_interval = check_interval

        if max_workers is not None:
            self.max_workers = max_workers

        if agent_start_timeout is not None:
            self.agent_start_timeout = agent_start_timeout

        if agent_stop_timeout is not None:
            self.agent_stop_timeout = agent_stop_timeout

        if enable_command_interface is not None:
            self.enable_command_interface = enable_command_interface

        if command_zmq_address is not None:
            self.command_zmq_address = command_zmq_address

        if allowed_commands is not None:
            self.allowed_commands = allowed_commands

        if run_mode is not None:
            self.run_mode = run_mode

        if history_max_events is not None:
            self.history_max_events = history_max_events

        if history_max_calls is not None:
            self.history_max_calls = history_max_calls

        if history_payload_bytes is not None:
            self.history_payload_bytes = history_payload_bytes

        if service_max_pending is not None:
            self.service_max_pending = service_max_pending

        if logs_collect_level is not None:
            self.logs_collect_level = logs_collect_level

        if logs_lines_per_agent is not None:
            self.logs_lines_per_agent = logs_lines_per_agent

        if gateway is not None:
            self.gateway = gateway

        if min_ready_time is not None:
            self.min_ready_time = min_ready_time

    @check("check_interval", "check_interval must be greater than 0.")
    def _check_interval_is_positive(self) -> bool:
        return self.check_interval > 0

    @check("max_workers", "max_workers must be greater than 0.")
    def _max_workers_is_positive(self) -> bool:
        return self.max_workers > 0

    @check("agent_start_timeout", "agent_start_timeout must be greater than 0.")
    def _agent_start_timeout_is_positive(self) -> bool:
        return self.agent_start_timeout > 0

    @check("agent_stop_timeout", "agent_stop_timeout must be greater than 0.")
    def _agent_stop_timeout_is_positive(self) -> bool:
        return self.agent_stop_timeout > 0

    @check("min_ready_time", "min_ready_time must be a finite number of at least 0.")
    def _min_ready_time_is_finite_and_nonnegative(self) -> bool:
        return 0 <= self.min_ready_time < math.inf

    @check(
        "command_zmq_address",
        "command_zmq_address must be specified when enable_command_interface is True.",
    )
    def _command_interface_has_address(self) -> bool:
        return not self.enable_command_interface or bool(self.command_zmq_address)

    @check(
        "run_mode",
        "run_mode is required and must be one of RunMode.STOP_ON_EMPTY or RunMode.DAEMON.",
    )
    def _run_mode_is_set(self) -> bool:
        return isinstance(getattr(self, "run_mode", None), RunMode)

    @check("history_max_events", "history_max_events must be greater than 0.")
    def _history_max_events_is_positive(self) -> bool:
        return self.history_max_events > 0

    @check("history_max_calls", "history_max_calls must not be negative.")
    def _history_max_calls_is_not_negative(self) -> bool:
        return self.history_max_calls >= 0

    @check(
        "history_payload_bytes",
        f"history_payload_bytes must be at least {MIN_PAYLOAD_BYTES}.",
    )
    def _history_payload_bytes_fits_a_cut_value(self) -> bool:
        return self.history_payload_bytes >= MIN_PAYLOAD_BYTES

    @check("service_max_pending", "service_max_pending must be greater than 0.")
    def _service_max_pending_is_positive(self) -> bool:
        return self.service_max_pending > 0

    @check(
        "logs_collect_level",
        "logs_collect_level must be the name of a loguru level, such as INFO.",
    )
    def _logs_collect_level_exists(self) -> bool:
        return _is_level(self.logs_collect_level)

    @check(
        "logs_lines_per_agent", "logs_lines_per_agent must be an integer of at least 1."
    )
    def _logs_lines_per_agent_is_positive_integer(self) -> bool:
        return type(self.logs_lines_per_agent) is int and self.logs_lines_per_agent >= 1


def _is_level(name: object) -> bool:
    try:
        return isinstance(name, str) and bool(logger.level(name))
    except ValueError:
        return False


class OrchestratorPlugin(BaseClass.Plugin):
    """
    Plugin class for the Orchestrator.

    This class can contain various plugins that extend orchestrator functionality.

    Plugins can be defined as class attributes (defaults) and overridden via constructor:

    Example:
        class MyOrchestratorPlugin(OrchestratorPlugin):
            custom_plugin = CustomPlugin()

        # Use default
        plugin1 = MyOrchestratorPlugin()

        # Override heartbeat
        plugin2 = MyOrchestratorPlugin(heartbeat=OrchestratorHeartbeatPlugin())
    """

    heartbeat: OrchestratorHeartbeatPlugin | None = None


class Orchestrator(BaseClass):
    """
    Orchestrator class to manages the agents.

    The Orchestrator provides centralized event management and coordination for all agents.
    Each agent communicates with the orchestrator through a line of its own, and the orchestrator
    handles all event processing and callback execution through its own event manager.

    This centralized approach eliminates event duplication and provides a single point
    of control for system-wide event handling.

    In a ``with`` block it starts at once. When the block ends it waits as `join()`
    does, or, if an exception is going through, stops as `shutdown()` does:

    ```python
    with Orchestrator() as orchestrator:
        orchestrator.apply(JobSpec("report", Report))
    ```

    A Deployment keeps `join()`, and so the block, waiting until Ctrl+C. Call
    `shutdown()` in the block to end before.

    Attributes:
        memory (OMemory): Memory to store the agents.
        event_manager (EventManager): Centralized event manager for handling all agent events.

    """

    Config: TypeAlias = OrchestratorConfig
    Plugin: TypeAlias = OrchestratorPlugin

    config: OrchestratorConfig
    plugin: OrchestratorPlugin

    def __init__(
        self,
        config: Optional[OrchestratorConfig] = None,
        plugin: Optional[OrchestratorPlugin] = None,
        name: Optional[str] = None,
        **settings,
    ):
        """
        Create an orchestrator. It opens its command port at once, if it has one.

        Args:
            config: The configuration. The defaults if None.
            plugin: The plugins of the orchestrator.
            name: Its name, which is also the one of its log file.
            **settings: The fields of the configuration, in place of ``config``:
                ``Orchestrator(max_workers=50)`` is
                ``Orchestrator(Orchestrator.Config(max_workers=50))``.

        Raises:
            TypeError: If a setting does not exist, or if there are both ``config``
                and settings.
        """
        super().__init__()
        if settings and config is not None:
            raise TypeError(
                f"Orchestrator got config and also {', '.join(sorted(settings))}: "
                "give every setting in one of the two ways"
            )

        self.config = config if config else self.Config(**settings)
        self.plugin = plugin if plugin else self.Plugin()
        self.name = name if name else self.__class__.__name__

        self.setup_logger()
        self._info()

        self.validate_config()
        # The command interface refuses a wrong one too, but after the plugins have
        # started and its port is open.
        permissions = ClientPermissions(self.config.allowed_commands)
        if self.config.enable_command_interface:
            told = ", ".join(f"{name} {permissions.label(name)}" for name in CLIENTS)
            self.logger.debug(f"Config: allowed_commands: {told}")

        self.memory = OMemory()
        self.msg_channel = AgentHub()
        """The lines with the agents, one for each attempt."""

        # Event store for history tracking
        event_store = EventStore(
            capacity=self.config.history_max_events,
            payload_max_bytes=self.config.history_payload_bytes,
            event_policies={
                OrchestratorEvent.AGENT_HEARTBEAT.value: BucketRingStore(2),
                CAPABILITY_INVOKED: RingBufferStore(self.config.history_max_calls),
            },
        )

        # Event bus combines EventManager + EventStore with automatic history tracking
        self.event_bus = OrchestratorEventBus(event_store)

        self.lifecycle_manager = AgentLifecycleManager(
            self.memory, self.config, self.logger
        )
        self.worker_pool = WorkerPoolScheduler(self.config.max_workers)
        self._start_lock = Lock()
        self.instance_id = uuid4().hex
        """Tells this orchestrator from the one that ran before a restart."""
        self._resources_lock = RLock()
        self._changes_open = 0
        self._generation = 0
        self._gateway: GatewayServer | None = None
        self._log_collector: LogCollector | None = None
        self._log_target: LogTarget | None = None
        self._log_pool: LogSource | None = None
        self._logs_refusal = (503, "The orchestrator has not started yet")
        """What to answer to who asks for the logs when they are not collected here."""
        self._monitor_closing = Event()
        self._history_lock = Lock()
        self._monitor_thread: Thread | None = None
        self._controller = WorkloadController(
            self.worker_pool,
            self._launch,
            self._stop_attempt,
            self._retire,
            self.lifecycle_manager.terminate_later,
            self.config.min_ready_time,
            warn=self.logger.warning,
        )

        # Message router for agent message handling (manages its own ChannelHandler)
        self.message_router = MessageRouter(
            self.event_bus, self.msg_channel, self.logger
        )
        self.lifecycle_manager.on_prepared = self.message_router.activate_generation

        self.capability_broker = CapabilityBroker(
            self.memory,
            self.msg_channel,
            self.logger,
            service_max_pending=self.config.service_max_pending,
            history=event_store if self.config.history_max_calls else None,
        )
        """Sends the calls of the Services to the agents and hands over the answers."""
        self.message_router.capability_broker = self.capability_broker
        self.message_router.on_readiness = lambda key, ready: self._controller.observe(
            key, ready=ready
        )
        self.message_router.on_progress = self._controller.report_progress
        self._reported_states = ReportedStates()
        self.message_router.on_state = self._reported_states.report
        self._controller.on_instances = self._reported_states.keep
        self.lifecycle_manager.on_stop_requested = self.capability_broker.stop_requested

        # Initialize plugin manager for centralized plugin management
        self.plugin_manager = PluginManager(self.plugin)
        self.plugin_manager.set_owner(self)
        self.plugin_manager.plugin_info()

        # Initialize orchestrator plugins
        self.plugin_manager.initialize_plugins()

        self.manifest_runtime: "ManifestRuntime | None" = None
        """Applies manifests; from the SDK, created when a client asks for it."""

        # Command interface for external CLI commands
        self.command_interface: Optional[CommandInterface] = None
        if self.config.enable_command_interface:
            self.command_interface = CommandInterface(
                orchestrator=self,
                zmq_address=self.config.command_zmq_address,
                allowed_commands=self.config.allowed_commands,
                event_store=event_store,
                logger=self.logger,
            )

        self._shutdown_completed = False
        """Whether shutdown() has already released everything."""
        self._shutdown_lock = Lock()

        self.start_time = time.time()
        """Set again by start(); initialized here so join() never reads it unset."""

        # Record orchestrator initialization event
        self.event_bus.event_store.record(
            category="orchestrator",
            event_name="INIT",
            severity="INFO",
            data={"run_mode": self.config.run_mode.value},
        )

        # Start channel handlers for agent messages and external commands
        self._setup_channel_handlers()

    def _setup_channel_handlers(self):
        """
        Start reading what the agents and the clients send.

        Starts MessageRouter for agent messages and CommandInterface for
        external commands (if enabled).
        """
        # Message router (always enabled) - manages its own ChannelHandler
        self.message_router.start()

        # Command interface (conditionally enabled)
        if self.command_interface:
            self.command_interface.start()

    def _shutdown_channel_handlers(self):
        """
        Stop all channel handlers gracefully.

        Stops the message router and command interface (if enabled),
        waiting for their threads to terminate properly.
        """
        self.message_router.stop(timeout=2.0)

        if self.command_interface:
            self.command_interface.stop(timeout=2.0)

    def _launch(
        self,
        revision: TemplateRevision,
        name: str,
        key: AttemptKey,
        workload: WorkloadRef,
    ) -> None:
        agent_class = revision.template.agent_class
        entry = self.lifecycle_manager.register_agent(
            agent_class,
            name,
            workload_ref=workload,
            workload_revision=revision.number,
        )
        entry.instance_id = key.instance_id
        entry._generation_id = key.generation - 1
        entry.log_target = self._log_target
        entry.log_pool = self._log_pool
        entry.stop_timeout = self.config.agent_stop_timeout
        self._reported_states.launched(key, workload.name, name)
        attempt = self.lifecycle_manager.prepare_start(name)

        def inputs():
            config, plugin = revision.copy_inputs()
            heartbeat = self.plugin_manager.get_plugin("heartbeat")
            if isinstance(heartbeat, OrchestratorHeartbeatPlugin):
                plugin = heartbeat.inject_agent_heartbeat_plugin(plugin, agent_class)
            # Not before, in the thread that every workload waits for: it may wait.
            entry.kwargs["link"] = self.msg_channel.open(
                key, process=not _runs_in_a_thread(agent_class)
            )
            return config, plugin

        try:
            self.event_bus.emit(
                OrchestratorEvent.AGENT_REGISTERED,
                agent_name=name,
                history_data=entry.workload_data(),
            )
        except Exception as error:
            self.logger.error(f"Failed to publish admission for '{name}': {error}")
        self.lifecycle_manager.launch(attempt, inputs, self._controller.observe)

    def _stop_attempt(self, name: str, key: AttemptKey) -> None:
        self.lifecycle_manager.stop_agent(name, key, background=True)

    def _retire(self, name: str, terminal: TerminalAttempt) -> None:
        # What it said last must be handled while the attempt still counts. The
        # monitor has done it already, except for an attempt that never started.
        self.msg_channel.finish(terminal.key)
        self._reported_states.ended(terminal.key)
        entry = self.memory.get_agent(name)
        if entry is None:
            return
        try:
            self.lifecycle_manager.mark_terminated(name, terminal.key)
            with self._history_lock:
                if not self._monitor_closing.is_set():
                    self._publish_terminal(entry, terminal)
            self._end_logs(entry, terminal)
        except Exception as error:
            self.logger.error(f"Failed to record termination for '{name}': {error}")
        finally:
            self.message_router.retire_generation(terminal.key)
            self.memory.remove_agent(name)

    def register_event(self, event_type, callback):
        """
        Register a callback function for a specific event type.

        Args:
            event_type: The type of event to listen for (e.g., OrchestratorEvent.AGENT_STARTED).
            callback: The callback function to execute when the event occurs.
                     The callback will receive the event data as arguments.

        Example:
            orchestrator.register_event(OrchestratorEvent.AGENT_STARTED, on_agent_start)
            orchestrator.register_event(OrchestratorEvent.AGENT_TERMINATED, on_agent_terminated)
        """
        self.event_bus.register_callback(event_type, callback)
        self.logger.debug(f"Event callback registered for event type: {event_type}")

    def start(self) -> None:
        """Activate workload reconciliation and the configured HTTP gateway."""
        with self._start_lock:
            if self._monitor_thread is not None:
                return
            if self._controller.closed.is_set():
                raise RuntimeError("Workload admissions are closed")
            self._gateway = self._start_gateway()
            try:
                self._start_logs()
                self._controller.start()
                self.start_time = time.time()
                monitor = Thread(
                    target=self._monitor_runtime,
                    name=f"RuntimeMonitor:{self.name}",
                    daemon=True,
                )
                monitor.start()
                self._monitor_thread = monitor
                atexit.register(self._at_exit)
            except BaseException:
                if self._gateway is not None:
                    self._gateway.request_stop()
                    self._gateway.join()
                    self._gateway = None
                self._stop_logs()
                raise

    def _send_logs_with(self, pool: AgentLogs) -> None:
        """Send the lines of the agents where those of the pool that runs them go.

        Called by the pool before ``start()``. Nothing is collected here, even if
        this orchestrator has a command interface.
        """
        self._logs_refusal = (
            409,
            "The logs are collected by the orchestrator that runs this pool",
        )
        self._log_pool = pool.source
        self._log_target = pool.target

    def _start_logs(self) -> None:
        """Collect what the agents write, if there is a way to read it."""
        interface = self.command_interface
        if (
            self._log_target is not None
            or interface is None
            or not interface.command_handler.permissions.some_client_has("logs")
        ):
            return

        def is_alive(source: LogSource) -> bool:
            if source.pool is not None:
                return collector.is_writing(source.agent)
            return source.agent in self._controller.instance_names

        store = MemoryLogStore(
            self.config.logs_lines_per_agent,
            is_alive,
        )
        try:
            collector = LogCollector(store, self.config.logs_collect_level)
        except zmq.ZMQError as error:
            # To read the logs is a help: the agents can work without.
            self._logs_refusal = (503, f"The logs are not collected: {error}")
            self.logger.warning(f"The logs of the agents are not collected: {error}")
            return
        self._log_collector = collector
        self._log_target = collector

    def _stop_logs(self) -> None:
        if self._log_collector is not None:
            self._log_collector.close()

    def _start_gateway(self) -> "GatewayServer | None":
        config = self.config.gateway
        if config is None:
            return None
        if not isinstance(config, GatewayConfig):
            raise ValueError("gateway must be a GatewayConfig")
        try:
            from PyOrchestrate.web_interface.gateway_server import GatewayServer
        except ModuleNotFoundError as error:
            if error.name not in {"fastapi", "starlette", "uvicorn"}:
                raise
            raise RuntimeError(
                "The HTTP gateway requires the 'web' extra: "
                f"{install_command('web')}"
            ) from error
        gateway = GatewayServer(self, config)
        gateway.start()
        self.logger.info(f"HTTP gateway listening on {gateway.address}")
        return gateway

    @property
    def gateway_address(self) -> tuple[str, int] | None:
        """Return the listener's bound address while the server is running."""
        gateway = self._gateway
        return gateway.address if gateway is not None else None

    @property
    def generation(self) -> int:
        """Count the changes to the resources, from any source.

        It grows when a Deployment, ConfigMap, Service, Route, ``max_workers`` or the
        definition of a Job that a manifest manages really changes. The other Jobs,
        the runs of any Job and the states of the replicas do not count.
        """
        return self._generation

    def resources(self) -> Resources:
        """Return the resources in force, with their configuration values."""
        with self._resources_lock:
            gateway, controller = self.config.gateway, self._controller
            jobs, classes = controller.jobs, controller.agent_classes
            return Resources(
                self._generation,
                self.config.max_workers,
                controller.config_maps,
                controller.deployments,
                classes,
                self.capability_broker.services(),
                gateway.routes if gateway is not None else (),
                {name: job for name, job in jobs.items() if job.managed},
                {name: job for name, job in jobs.items() if not job.managed},
                tuple(cls for cls in controller.accepted_classes if cls not in classes),
            )

    @contextmanager
    def _changing(self) -> Iterator[None]:
        """Keep other changes out, and count the ones made inside as one.

        Clients wait meanwhile, so do not run agent validators inside: they are
        user code of any duration.
        """
        with self._resources_lock:
            before = None if self._changes_open else self.resources()
            self._changes_open += 1
            try:
                yield
            finally:
                self._changes_open -= 1
                if before is not None and self.resources() != before:
                    self._generation += 1

    def replace_routes(self, routes: list[RouteSpec] | tuple[RouteSpec, ...]) -> None:
        """Replace every Route of the running HTTP gateway.

        The next request uses the new Routes; the listener keeps its address and
        its token. Rejected Routes leave the previous ones serving.

        Args:
            routes: The complete new set, as a list or a tuple.

        Raises:
            ValueError: If the Routes are invalid, or one grants side effects and
                the gateway has no bearer token.
            RuntimeError: If the orchestrator has no running gateway.
        """
        gateway, config = self._gateway, self.config.gateway
        if gateway is None or config is None:
            raise RuntimeError("The orchestrator has no running HTTP gateway")
        updated = replace(config, routes=as_tuple(routes, "routes"))
        with self._changing():
            gateway.replace_routes(updated.routes)
            self.config.gateway = updated

    def apply_config_map(self, spec: ConfigMapSpec) -> ConfigMapSnapshot:
        """Publish non-sensitive configuration and return its committed metadata."""
        self._require_admissions()
        prepared = prepare_config_map(spec)
        keys = tuple(json.loads(prepared.canonical_json))
        with self._changing():
            return self._controller.apply_config_map(prepared, keys)

    def config_map(self, name: str) -> ConfigMapSnapshot:
        """Inspect a named ConfigMap without returning its values."""
        return self._controller.config_maps[name].snapshot

    def apply_service(self, spec: ServiceSpec) -> ServiceSpec:
        """Register or replace an internal Service mapping for future calls."""
        with self._changing():
            return self.capability_broker.apply_service(spec)

    def apply(self, spec: WorkloadSpec) -> WorkloadSnapshot:
        """Accept workload intent and return its published status.

        A Job starts when it is defined, unless its ``start`` is ``"manual"``. A Job
        that is already there is only edited: its next run, which `run_job` starts,
        uses the new definition, and an open run ends as it started.

        A new ``depends_on`` counts at once for what has not started yet, and never
        stops what has.

        Raises:
            ValueError: If the spec is not valid, its ``depends_on`` closes a cycle or
                its name belongs to a workload of the other type or being removed.
            RuntimeError: If the orchestrator is not running.
        """
        snapshot = self._apply(spec)
        known = {item.name for item in self.workloads()}
        for name in snapshot.depends_on:
            if name not in known:
                self.logger.warning(
                    f"Workload {spec.name!r} depends on {name!r}, which does not "
                    "exist yet: it waits until it is applied"
                )
        return snapshot

    def _apply(self, spec: WorkloadSpec) -> WorkloadSnapshot:
        """Do the same without a word about the dependencies still to come."""
        self._require_admissions()
        # Outside the lock, because it runs the agent's Config validator.
        maps = prepared_maps(self._controller.config_maps)
        return self._accept(prepare_spec(spec, config_maps=maps))

    def _accept(
        self,
        prepared: PreparedSpec,
        *,
        managed: bool = False,
        check_cycles: bool = True,
    ) -> WorkloadSnapshot:
        with self._changing():
            return self._controller.apply(
                prepared, managed=managed, check_cycles=check_cycles
            )

    def _manage_job(self, name: str) -> WorkloadSnapshot:
        with self._changing():
            return self._controller.manage_job(name)

    def scale(self, name: str, replicas: int) -> WorkloadSnapshot:
        """Set a Deployment target and record any required stop requests."""
        self._require_admissions()
        validate_count("replicas", replicas, 0)
        with self._changing():
            return self._controller.scale(name, replicas)

    def rollout(self, name: str) -> WorkloadSnapshot:
        """Replace the replicas of a Deployment still on an older revision.

        ``apply`` pins running replicas to the revision they started with; this
        moves them to the current one. A ready replica is stopped only once all
        the others have been ready for ``Config.min_ready_time``, so at most one
        is missing at a time, and with a single replica there is a short
        interruption. When the current revision does not stay ready the rollout
        waits, keeping the remaining replicas: apply a working template and roll
        out again. A failure that comes later than ``min_ready_time`` is not seen.

        A replaced process that ignores its stop for ``Config.agent_stop_timeout``
        is terminated. A thread cannot be: it keeps its slot until it returns.

        Every replica needs a worker slot. With more replicas than slots, the
        queued ones are never ready and the rollout does not progress.

        Args:
            name: The Deployment.

        Returns:
            The status right after the request; replacement continues in the
            background.

        Raises:
            KeyError: If no workload has this name.
            ValueError: If the workload is being removed.
            WorkloadTypeError: If the workload is a Job.
            RuntimeError: If the orchestrator is not running.
        """
        self._require_admissions()
        with self._changing():
            return self._controller.rollout(name)

    def cancel(self, name: str) -> WorkloadSnapshot:
        """Cancel the open run of a Job; without one, change nothing."""
        return self._controller.cancel(name)

    def run_job(self, name: str) -> WorkloadSnapshot:
        """Run a Job that has no open run, for the first time or again.

        The run follows the definition applied last, from the beginning. It has a
        ``workload_id`` of its own and counts its attempts from zero. It takes the
        place of the one before in ``workload()`` and ``workloads()``; the event
        history keeps them all. Settings taken from a ConfigMap have the values
        published now.

        In ``RunMode.STOP_ON_EMPTY`` an orchestrator that is being joined ends with
        its last workload, so a Job can run only while something else runs;
        ``join()`` then waits for the new run too.

        Args:
            name: The Job.

        Returns:
            The status of the new run, queued if there is no free worker slot.

        Raises:
            KeyError: If no workload has this name.
            WorkloadTypeError: If the workload is a Deployment.
            ValueError: If the last run has not ended, which includes a cancelled
                one still stopping, if the Job was run or changed meanwhile, or if
                its settings are no longer valid, for example because a ConfigMap
                is gone.
            RuntimeError: If the orchestrator is not running.
        """
        self._require_admissions()
        ticket = self._controller.job_to_run(name)
        maps = prepared_maps(self._controller.config_maps)
        try:
            # Outside the lock, because it runs the agent's Config validator.
            prepared = prepare_spec(ticket.spec, config_maps=maps)
        except Exception as error:
            raise ValueError(f"Job {name!r} cannot run: {error}") from error
        with self._changing():
            return self._controller.run_job(prepared, ticket)

    def remove(self, name: str) -> None:
        """Stop a workload and forget it.

        Returns once the removal is accepted. The workload stays in
        ``workloads()``, and its name stays reserved, until its last instance has
        stopped: meanwhile ``apply``, ``scale`` and ``rollout`` raise
        ``ValueError``. A process that ignores its stop for
        ``Config.agent_stop_timeout`` is terminated; a thread cannot be. Services
        pointing at the workload are kept.

        Args:
            name: The Deployment or Job.

        Raises:
            KeyError: If no workload has this name.
            RuntimeError: If the orchestrator is not running.
        """
        self._require_admissions()
        with self._changing():
            self._controller.remove(name)

    def remove_service(self, name: str) -> None:
        """Forget a Service; calls already dispatched still get their answer.

        Raises:
            KeyError: If no Service has this name.
        """
        with self._changing():
            self.capability_broker.remove_service(name)

    def remove_config_map(self, name: str) -> None:
        """Forget a ConfigMap; workloads keep the values they already resolved.

        Raises:
            KeyError: If no ConfigMap has this name.
            RuntimeError: If the orchestrator is not running.
        """
        self._require_admissions()
        with self._changing():
            self._controller.remove_config_map(name)

    def resize(self, max_workers: int) -> None:
        """Change how many agents can run at once.

        More slots admit queued agents at once. Fewer slots never stop a running
        agent: none starts until enough of them have ended.

        Args:
            max_workers: The new capacity, at least 1.

        Raises:
            ValueError: If ``max_workers`` is not a positive integer.
        """
        validate_count("max_workers", max_workers, 1)
        with self._changing():
            self.worker_pool.resize(max_workers)
            self.config.max_workers = max_workers
            self._controller.wake()

    def workloads(self) -> tuple[WorkloadSnapshot, ...]:
        """Return the latest published workload snapshots."""
        return self._controller.snapshots

    def workload(self, name: str) -> WorkloadSnapshot:
        """Return the latest published status of a named workload."""
        return self._controller.inspect(name)

    def wait(self, name: str, timeout: float | None = None) -> WorkloadSnapshot:
        """Wait until a Job has ended or a Deployment is ready.

        A Job has ended when its open run has, whatever the result: look at
        ``result`` in the snapshot. A Deployment is ready when it has as many ready
        replicas as it wants, of any revision: it does not wait for a `rollout`.

        Args:
            name: The Job or the Deployment.
            timeout: The most seconds to wait. Without a limit if None.

        Returns:
            The snapshot that ended the wait. By now the workload may have changed.

        Raises:
            TimeoutError: If the time is over, with the reason when it is known.
            KeyError: If no workload has this name, or it is removed meanwhile.
            ValueError: If the Job has never been run, so there is no end to wait for.
            RuntimeError: If the orchestrator shuts down before the Deployment is
                ready. A Job gets the result it ends with.
        """
        return self._controller.wait(name, timeout)

    def reported_state(self, workload: str | None = None) -> tuple[ReportedState, ...]:
        """Return what the agents said last with ``report_state()``.

        There is one for each replica that reported something, in the order they
        started. The one of an attempt that ended stays until the replica starts
        again or is removed; of a Job, until it is run again.

        Args:
            workload: Only the replicas of this one.

        Raises:
            KeyError: If no workload has this name.
        """
        if workload is not None:
            self._controller.inspect(workload)
        return self._reported_states.read(workload)

    def _require_admissions(self) -> None:
        if self._controller.closed.is_set():
            raise RuntimeError("Workload admissions are closed")
        if self._monitor_thread is None:
            raise RuntimeError(
                "The orchestrator has not started: call start() first, or work in a "
                "`with Orchestrator() as orchestrator:` block"
            )

    def __enter__(self) -> Self:
        if self._controller.closed.is_set():
            raise RuntimeError("An orchestrator runs once: create another one")
        try:
            self.start()
        except BaseException:
            # The constructor has opened a port and some threads already.
            self.shutdown()
            raise
        return self

    def __exit__(self, kind: object, error: object, trace: object) -> None:
        if kind is None:
            self.join()
        else:
            self._shutdown_interruptibly()

    def stop(self) -> None:
        """Close admission and request cooperative stop for admitted attempts."""
        with self._start_lock:
            if self._gateway is not None:
                self._gateway.request_stop()
            self._controller.close()

    def shutdown(self, timeout: float | None = None) -> List[str]:
        """
        Stop every agent and release everything the orchestrator owns.

        This is the teardown half of `join()`, callable on its own for an
        orchestrator that is not being driven by the main join loop — an inner
        orchestrator inside a `PoolAgent`, for instance.

        Notes:
            Agents are stopped and joined before resource teardown. A process
            agent that ignores the cooperative stop is force-terminated; a
            surviving thread or unfinished launch is quarantined or reported
            and retains its slot until it settles. A local monitor can finish
            cleanup after the lines of the agents close.

            Repeated or concurrent calls report which agents are currently
            alive without running teardown again.

        Args:
            timeout: Budget in seconds for the cooperative wait, shared by all
                agents. Defaults to `Config.agent_stop_timeout`.

        Returns:
            List[str]: Names of the agents still alive when the call returns.
        """
        # Claim teardown before closing admissions wakes a concurrent joiner.
        # A callback running during teardown can also request shutdown.
        if self._shutdown_lock.acquire(blocking=False):
            try:
                if not self._shutdown_completed:
                    self.stop()
                    self._shutdown(timeout)
                    self._shutdown_completed = True
                    atexit.unregister(self._at_exit)
            finally:
                self._shutdown_lock.release()
        return [
            agent.name
            for agent in self.memory.agents
            if agent.is_alive()
            or (
                (attempt := agent.current_attempt) is not None
                and not attempt.runtime.settled.is_set()
            )
        ]

    def _shutdown(self, timeout: float | None) -> None:
        self.logger.info("Orchestrator is shutting down...")

        if timeout is None:
            timeout = self.config.agent_stop_timeout

        try:
            survivors = self.lifecycle_manager.shutdown_all(
                timeout=timeout, request_stop=False
            )
            if not survivors:
                self._controller.drained.wait()
            if survivors:
                self.logger.critical(
                    f"Agents still alive after shutdown: {', '.join(survivors)}"
                )

            # Track orchestrator shutdown
            self.event_bus.event_store.record(
                category="orchestrator",
                event_name="SHUTDOWN",
                severity="INFO",
                data={
                    "total_agents": str(len(self.memory.agents)),
                    "surviving_agents": str(len(survivors)),
                },
            )
        finally:
            # Before the router and the command interface stop: the calls still
            # waiting fail now, and the interface sends their answers before it
            # closes its socket. After the agents, so a call they finish while
            # stopping still gets its answer. Even if the steps above raised: a
            # call left waiting would hold its caller until the timeout.
            with self._history_lock:
                self._monitor_closing.set()
            try:
                self.capability_broker.close()
            finally:
                # After the agents: each would wait for it to close its own logs.
                self._stop_logs()
                if self._gateway is not None and not self._gateway.join():
                    self.logger.warning("HTTP gateway did not stop in time")

        # Stop all channel handlers
        self._shutdown_channel_handlers()

        # Finalize plugins
        self.plugin_manager.finalize_plugins()

        self._release_resources()

    def _release_resources(self) -> None:
        """
        Release the threads and handles the orchestrator itself owns.

        Runs after the channel handlers are stopped. Quarantined threads may
        still finish their own cleanup after the lines of the agents close.
        """
        try:
            self.event_bus.shutdown()
        except Exception as error:
            self.logger.error(f"Failed to shut the event bus down: {error}")

        try:
            self.msg_channel.close()
        except Exception as error:
            self.logger.error(f"Failed to close the lines of the agents: {error}")

    def _arm_auto_exit(self) -> None:
        if self.config.run_mode is RunMode.STOP_ON_EMPTY:
            self._controller.arm()

    def join(self) -> None:
        """
        Arm automatic exit in STOP_ON_EMPTY and wait for engine shutdown.

        Notes:
            Ctrl+C is a request to stop: the agents are stopped as `shutdown()`
            does, and the call returns without raising `KeyboardInterrupt`. A
            second Ctrl+C terminates the process agents that have not stopped
            yet, without waiting for `Config.agent_stop_timeout`.
        """
        if self._monitor_thread is None and not self._controller.closed.is_set():
            self.start()
        self._arm_auto_exit()
        try:
            while not self._controller.closed.wait(_CTRL_C_CHECK_INTERVAL):
                pass
        except KeyboardInterrupt:
            self.logger.info("Interrupted. Press Ctrl+C again not to wait for agents.")
        self._shutdown_interruptibly()

    def _shutdown_interruptibly(self) -> None:
        """Shut down, and stop waiting for the agents at the next Ctrl+C."""
        try:
            self.shutdown()
        except KeyboardInterrupt:
            self.shutdown(timeout=0)

    def _at_exit(self) -> None:
        """
        Stop the agents of a program that Ctrl+C ends without a `shutdown()`.

        `multiprocessing` waits at exit for the processes still running. Ctrl+C
        does not reach the agents, so nothing else would end that wait. This
        hook runs before its own, being registered later.
        """
        try:
            if not isinstance(getattr(sys, "last_value", None), KeyboardInterrupt):
                self._wait_for_agents()
                return
        except KeyboardInterrupt:
            pass
        self._shutdown_interruptibly()

    def _wait_for_agents(self) -> None:
        told = False
        while running := [a for a in self.memory.agents if a.is_alive()]:
            if not told:
                self.logger.info("Waiting for the agents to end. Ctrl+C stops them.")
                told = True
            running[0]._join_instance()

    def _monitor_runtime(self) -> None:
        while True:
            for key in self.lifecycle_manager.monitor.expired_starts():
                self._controller.startup_expired(key)
            for terminal in self.lifecycle_manager.monitor.scan():
                # What it said last reaches the controller before its end does.
                self.msg_channel.finish(terminal.key)
                self._controller.terminal(terminal)
            if self._monitor_closing.is_set() and self.worker_pool.occupied_count == 0:
                return
            self._wait_for_next_check()

    def _wait_for_next_check(self) -> None:
        interval = self.config.check_interval
        # A wait above TIMEOUT_MAX, such as an infinite one, raises OverflowError.
        if self._controller.closed.wait(min(interval, TIMEOUT_MAX)):
            # shutdown() waits for the monitor to see the agents end.
            time.sleep(min(interval, _SHUTDOWN_CHECK_INTERVAL))

    def _end_logs(self, entry: AgentEntry, terminal: TerminalAttempt) -> None:
        """Let the logs say why an agent failed, if it did not itself."""
        if self._log_target is None:
            return
        outcome = terminal.outcome
        failed = outcome.kind is OutcomeKind.FAILED
        failure = (outcome.reason or "Agent failed") if failed else None
        tell_ended(self._log_target, entry.log_source(terminal.key), failure)

    def _publish_terminal(self, entry: AgentEntry, terminal: TerminalAttempt) -> None:
        data: dict[str, object] = {
            **entry.workload_data(),
            "instance_id": terminal.key.instance_id,
            "generation_id": terminal.key.generation,
            "outcome": terminal.outcome.kind.value,
        }
        if terminal.outcome.reason:
            data["reason"] = terminal.outcome.reason
        if terminal.exit_code is not None:
            data["exit_code"] = terminal.exit_code
        if terminal.unexplained:
            self.logger.error(f"Agent '{entry.name}' failed: {terminal.outcome.reason}")
        if terminal.outcome.kind is OutcomeKind.FAILED:
            self.event_bus.emit(
                OrchestratorEvent.AGENT_ERROR,
                agent_name=entry.name,
                error_message=terminal.outcome.reason or "Agent failed",
                history_data=data,
            )
        self.message_router.notify_agent_terminated(entry.name, terminal.key, data)

    def _info(self):
        self.logger.debug(f"Config: check_interval={self.config.check_interval}")
        self.logger.debug(f"Config: max_workers={self.config.max_workers}")
        self.logger.debug(
            f"Config: agent_start_timeout={self.config.agent_start_timeout}"
        )
        self.logger.debug(
            f"Config: enable_command_interface={self.config.enable_command_interface}"
        )
        if self.config.enable_command_interface:
            self.logger.debug(
                f"Config: command_zmq_address={self.config.command_zmq_address}"
            )
        # Log run_mode explicitly (mandatory)
        rm = getattr(self.config, "run_mode", None)
        if isinstance(rm, RunMode):
            self.logger.debug(f"Config: run_mode={rm.value}")
        else:
            self.logger.debug(f"Config: run_mode={rm}")
