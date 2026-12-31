"""
BaseAgent module.
"""

import threading
import multiprocessing
from multiprocessing.process import BaseProcess
import os
import signal
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Literal,
    Optional,
    Protocol,
    TypeAlias,
    final,
)
from enum import Enum
from functools import partial
from dataclasses import dataclass

from loguru import logger

from PyOrchestrate.core.attempt import (
    AttemptKey,
    AttemptOutcome,
    OutcomeKind,
    OutcomeWriter,
)
from PyOrchestrate.core.agent.parent_watch import watch_parent
from PyOrchestrate.core.agent.state_reports import (
    StateReports,
    read_state,
)
from PyOrchestrate.core.base.base import BaseClass
from PyOrchestrate.core.messages import (
    AgentClosing,
    AgentMessage,
    AgentReady,
    AgentStarted,
    Progress,
)
from PyOrchestrate.core.plugins.plugin_manager import PluginManager
from PyOrchestrate.core.utilities.validation import ConfigValidationError
from PyOrchestrate.core.utilities.agent_line import AgentLink
from PyOrchestrate.core.utilities.process_event import ProcessEvent
from PyOrchestrate.core.capabilities.declaration import collect_capabilities
from PyOrchestrate.core.capabilities.server import CapabilityServer
from PyOrchestrate.core.capabilities.service import ServiceClient
from PyOrchestrate.core.capabilities.errors import AgentStoppingError, CapabilityError
from PyOrchestrate.core.base.base import _logging_level
from PyOrchestrate.core.logs.outlet import AgentLogs
from PyOrchestrate.utilities.logguru import _LoggerDefaults

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


class AgentTerminationStatus(Enum):
    """Represents the termination status of an agent."""

    SUCCESS = "success"  # Normal termination
    WARNING = "warning"  # Terminated with warnings
    ERROR = "error"  # Terminated with errors
    CRITICAL = "critical"  # Terminated with critical errors


class AgentConfig(BaseClass.Config):
    """
    Base agent configuration class.

    Class attributes store default values for configuration parameters. These values can be
    overridden either in derived classes or through constructor arguments.

    User-defined attributes follow the same pattern: a derived class declares them, then
    constructor arguments can override them.

    Attributes:
        logger_config (LoggerConfig): Configuration for the logger.
        validation_policy (ValidationPolicy): Policy for validation management.

    Examples:
        Creating a custom configuration for a ChatAgent:

        >>> class ChatAgentConfig(BaseAgent.Config):
        ...     model_name = "gpt-3.5-turbo"  # Default model name
        ...     max_tokens = 1000             # Default maximum tokens per request
        ...     temperature = 0.7             # Default temperature for sampling

        >>> # Default configuration
        >>> default_chat_config = ChatAgentConfig()

        >>> # Custom configuration
        >>> custom_chat_config = ChatAgentConfig(
        ...     model_name="gpt-4",
        ...     max_tokens=2000,
        ...     temperature=0.9
        ... )
    """

    pass


class AgentPlugin(BaseClass.Plugin):
    """
    Plugin class for agents.

    This class can contain various plugins that extend agent functionality.

    Plugins can be defined as class attributes (defaults) and overridden via constructor:

    Example:
        ```python
        class MyPlugin(AgentPlugin):
            zmq = ZeroMQPubSub("tcp://*:5555", zmq.PUB)

        # Use default
        plugin1 = MyPlugin()

        # Override heartbeat
        plugin2 = MyPlugin(heartbeat=AgentHeartbeatTimerPlugin())
        ```
    """

    pass


def _discard_blocked_sigint() -> None:
    """Discard Ctrl+C from now on, if the orchestrator started us without it.

    The programs an agent starts inherit a blocked signal, but not a handler:
    this way Ctrl+C still ends them, and `setup()` can install another handler.
    """
    if not hasattr(signal, "pthread_sigmask"):  # Windows
        return
    if signal.SIGINT in signal.pthread_sigmask(signal.SIG_BLOCK, ()):
        signal.signal(signal.SIGINT, lambda signum, frame: None)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT})


@dataclass(frozen=True)
class AgentRuntime:
    """What the orchestrator knows about one run of an agent, in `self.runtime`."""

    attempt: int
    """Which start of the agent's place in its workload this is, from 1.

    In a Job it is the attempt number: 1, then 2 at the first retry. It starts
    again from 1 at every run of the Job.

    In a Deployment it counts how many times this replica was started,
    replacements after a successful exit included: it is not a number of
    failures.

    It is 0 for an agent started without an orchestrator.
    """


class _ProgressReports:
    """The last percentage an agent sent, kept in step between its threads."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.sent: int | None = None

    def __reduce__(self):
        return _ProgressReports, ()  # A process gets a lock of its own.


class BaseAgent(BaseClass, ABC):
    """
    Abstract base class for all agents.

    This class provides a common interface for agent lifecycle management, defining
    the essential methods that an agent must implement.

    Each agent manages two types of events:

    - state_events: For managing the agent's internal state
    - control_events: For handling external commands

    Events are communicated to the orchestrator through the link of the agent,
    allowing centralized event management and coordination. The orchestrator
    handles all event processing and callback execution.

    Usage:
        Derived classes must implement the `execute` method to define their core logic.
        The `setup` method can be optionally overridden to perform initialization
        before the execution begins.

    Notes:
        The hooks do not need to call the parent implementation with super(), and
        may do it anywhere. What the class needs at that point is done once: by the
        call or, without one, right after the hook.

    Attributes:
        config (BaseAgentConfig): Configuration parameters that define the agent's behavior.
        plugin (PluginProtocol): Plugin interface for agent extension.
        state_events (StateEvents): Events for internal state management.
        control_events (ControlEvents): Events for external command handling.

    """

    a_type: str = ""
    _pyorchestrate_async: ClassVar[bool] = False
    """Whether the capabilities are coroutines."""

    Config: TypeAlias = AgentConfig
    Plugin: TypeAlias = AgentPlugin

    class StateEvents:
        """
        Events related to the internal state of the agent.

        Attributes:
            start_event: Event to signal that the agent is starting.
            ready_event: Event to signal that the agent is ready to start the execution.
            close_event: Event to signal that the agent has completed the execution.
        """

        def __init__(self, start_event, ready_event, close_event):
            self.start_event = start_event
            self.ready_event = ready_event
            self.close_event = close_event

    class ControlEvents:
        """
        Events related to external commands.

        Attributes:
            setup_event: Event to signal that the agent can make the setup.
            execute_event: Event to signal that the agent can make the execution.
            stop_event: Event to signal that the agent must stop.
        """

        def __init__(self, setup_event, execute_event, stop_event):
            self.setup_event = setup_event
            self.execute_event = execute_event
            self.stop_event = stop_event

    def __init__(
        self,
        name: Optional[str] = None,
        config: Optional[AgentConfig] = None,
        plugin: Optional[AgentPlugin] = None,
        a_type: Literal["process", "thread"] = "process",
        control_events: Optional[ControlEvents] = None,
        state_events: Optional[StateEvents] = None,
        link: AgentLink | None = None,
        generation_id: int = 0,
        outcome_writer: OutcomeWriter | None = None,
        **kwargs,
    ):
        """
        Creates an agent with the specified configuration and event handlers.
        The agent can be identified by its name in logs and uses events to
        manage its lifecycle and respond to external commands. The agent type
        determines whether it will run as a process or thread.

        The agent's behavior is defined by two types of events:

        - State events track the agent's internal state transitions
        - Control events handle external commands and execution flow

        Events are communicated to the orchestrator through the link,
        allowing centralized event management and coordination.

        Additional keyword arguments are automatically stored as instance
        attributes, allowing for flexible extension of the agent's properties.

        Args:
            name (str | None): The agent name.
            config (BaseAgentConfig): The agent configuration.
            plugin (BaseAgentPlugin): The plugin interface for agent extension.
            a_type (Literal["process", "thread"]): The agent type.
            control_events (ControlEvents, optional): Events for external command handling.
            state_events (StateEvents, optional): Events for internal state management.
            link (AgentLink, optional): The end of the line with the orchestrator,
                which carries the messages of the agent and those for it. Without
                it what the agent sends is dropped, and no capability is served.
            generation_id (int): Lifecycle generation assigned by the orchestrator.
            outcome_writer: Internal sink for the final logical attempt outcome.
            **kwargs: Additional keyword arguments for agent configuration.

        Raises:
            TypeError: If it is given a channel, which `link` has replaced.
        """
        for replaced in ("msg_channel", "capability_channel"):
            if replaced in kwargs:
                # As an attribute it would be ignored, and every message lost.
                raise TypeError(
                    f"{type(self).__name__} got '{replaced}', which no longer exists: "
                    "an agent takes 'link', the end of its line with the orchestrator"
                )
        super().__init__(**kwargs)

        self.config = config if config else self.Config()
        self.plugin = plugin if plugin else self.Plugin()
        self.name = name if name else self.__class__.__name__
        self.generation_id = generation_id
        self._attempt_key: AttemptKey | None = None
        self._outcome_writer = outcome_writer
        # Names that an agent would not choose for attributes of its own.
        self._pyorchestrate_in_setup = False
        self._pyorchestrate_link = AgentLink() if link is None else link
        self._pyorchestrate_logs: AgentLogs | None = None
        self._pyorchestrate_stop_timeout: float | None = None
        self._execution_completed = False
        self._pyorchestrate_progress = _ProgressReports()
        self._pyorchestrate_state = StateReports()

        self.start_time = 0
        """Timestamp when the agent started running."""
        self.a_type = a_type
        """The agent type (process or thread)."""
        self.termination_status = AgentTerminationStatus.SUCCESS
        """Agent termination status."""

        EventType = ProcessEvent if self.a_type == "process" else threading.Event

        self._validate_agent_class()

        ### TEMP EVENT MANAGEMENT
        # Initialize or populate state_events
        if state_events is None:
            self.state_events = self.StateEvents(
                start_event=EventType(),
                ready_event=EventType(),
                close_event=EventType(),
            )
        else:
            # Populate missing events in the provided state_events
            if state_events.start_event is None:
                state_events.start_event = EventType()
            if state_events.ready_event is None:
                state_events.ready_event = EventType()
            if state_events.close_event is None:
                state_events.close_event = EventType()
            self.state_events = state_events
        """Events related to the internal state of the agent."""

        # Initialize or populate control_events
        if control_events is None:
            self.control_events = self.ControlEvents(
                setup_event=EventType(),
                execute_event=EventType(),
                stop_event=EventType(),
            )
            # default set to ready
            self.control_events.setup_event.set()
            self.control_events.execute_event.set()
        else:
            # Populate missing events in the provided control_events
            if control_events.setup_event is None:
                control_events.setup_event = EventType()
                control_events.setup_event.set()  # default set to ready
            if control_events.execute_event is None:
                control_events.execute_event = EventType()
                control_events.execute_event.set()  # default set to ready
            if control_events.stop_event is None:
                control_events.stop_event = EventType()
            self.control_events = control_events
        """Events related to external commands."""
        ### TEMP EVENT MANAGEMENT

        self.plugin_manager = PluginManager(self.plugin)
        """Plugin manager for managing plugins."""
        self._service_client: ServiceClient | None = None
        # Pickled with the agent when it starts in a spawned process.
        self._logger_defaults = _LoggerDefaults()

    @property
    @final
    def runtime(self) -> AgentRuntime:
        """What the orchestrator knows about this run of the agent. Read-only."""
        return AgentRuntime(attempt=self.generation_id)

    @property
    @final
    def stopping(self) -> bool:
        """Whether the agent has been asked to stop. Read-only.

        A long `execute()`, `cycle()` or `runner()` looks at it to know when to
        return: nothing interrupts the code of an agent.
        """
        return self.control_events.stop_event.is_set()

    def wait_for_stop(self, timeout: float | None = None) -> bool:
        """Wait until the agent is asked to stop.

        It is the whole `execute()` of an agent that only serves capabilities, and,
        with a timeout, a pause that a stop interrupts.

        Args:
            timeout: The most seconds to wait. Without a limit if None.

        Returns:
            Whether the agent has been asked to stop: False if the time is over.
        """
        return self.control_events.stop_event.wait(timeout)

    def report_progress(self, percent: float) -> None:
        """Say how far the Job has got, for the web console and the snapshot.

        The value is cut to a whole number from 0 to 100, and sent only when that
        number changes, so it can be called at every step of a loop. It does not
        wait. Every attempt starts without a value.

        It is kept for a Job only: the report of a Deployment replica is ignored,
        and without an orchestrator nothing is sent. Nor is it from ``on_stop()``
        when the orchestrator stops a process agent: call it in ``on_close()``.

        Args:
            percent: How much of the whole Job is done, from 0 to 100. A value
                outside this range is brought inside it.

        Raises:
            TypeError: If it is not a number.
            ValueError: If it is not a number that can be compared, such as NaN.
        """
        if isinstance(percent, (bool, str, bytes, bytearray)):
            raise TypeError(f"percent must be a number, not {type(percent).__name__}")
        if percent != percent:  # Only NaN differs from itself.
            raise ValueError("percent must be a number from 0 to 100, not NaN")
        whole = int(min(100, max(0, percent)))
        if self._attempt_key is None:
            return
        reports = self._pyorchestrate_progress
        with reports.lock:  # Sent in the order in which they are compared.
            if whole == reports.sent:
                return
            reports.sent = whole
            self.send_message(Progress(whole))

    def report_state(self, state: "DataclassInstance") -> None:
        """Show how the work is going, in the web console, the CLI, HTTP and MCP.

        Every call replaces the whole state. It can be called at every step of a
        loop: it does not wait, and at most one state per second is sent, the last
        one. The last state of an agent that ends is always sent, and stays visible
        until the replica starts again or is removed.

        Without an orchestrator the state is checked and nothing is sent. The same
        goes for a call made in ``__init__``, in ``on_stop()`` of a process agent
        or in a process that the agent forks.

        Args:
            state: An instance of a dataclass. Its fields are ``int``, ``float``,
                ``bool``, ``str`` or ``Literal``, each of them also with ``| None``;
                ``Annotated[int, "Messages in the queue"]`` describes one. A string
                longer than 500 characters is cut. Do not put secrets in it: every
                permission preset lets a client read it.

        Raises:
            TypeError: If it is not an instance of a dataclass, or if a field has a
                type that is not supported or a value of another type.
            ValueError: If a value is NaN or infinite.
        """
        self._pyorchestrate_state.put(read_state(state))

    def call_service(
        self,
        service: str,
        capability: str,
        args: dict[str, Any],
        *,
        timeout: float = 5.0,
    ) -> Any:
        """Invoke a capability by Service name and return its JSON-ready result.

        An agent may call every capability, those declared with
        ``side_effects=True`` too: that permission is for callers from outside.

        The call blocks its thread. Several threads of the agent can call at the
        same time, up to ``Orchestrator.Config.service_max_pending``.

        When every replica is busy the call waits its turn, in order of arrival.
        ``timeout`` covers the wait too: a call that runs out of time before a
        replica takes it is never executed. From then on the capability's own
        limit applies as well, and a timeout may occur after execution started.

        When the agent is asked to stop, the calls in progress fail at once with
        503, and so does any call made later; the capability may still complete.
        """
        client = self._pyorchestrate_services()
        return client.call(service, capability, args, timeout=timeout)

    def _pyorchestrate_services(self) -> ServiceClient:
        if self._service_client is None:
            raise CapabilityError("Service calls require a running managed agent", 503)
        return self._service_client

    @final
    def run(self) -> None:
        """
        @final

        Main method to run the agent.

        Warnings:
            Do not override this method. If you need to implement custom logic when the agent is started, you can
            override the `setup` and `execute` methods.

        Notes:
            The runtime reports success after normal execution and cleanup. An
            execution or cleanup exception reports failure, and a cooperative
            stop before completion reports cancellation.

        Returns:
            None
        """
        self.start_time = time.time()
        if self.a_type == "process":
            _discard_blocked_sigint()
        capability_server: CapabilityServer | None = None
        outcome = AttemptOutcome(OutcomeKind.SUCCEEDED)
        try:
            if self._pyorchestrate_link.connected:
                self._service_client = ServiceClient(self, self._pyorchestrate_link)
            self.setup_logger()
            if self._pyorchestrate_logs is not None:
                level = _logging_level(self.config.logger_config.level)
                self.logger = self._pyorchestrate_logs.attach(self.logger, level)
            stop_timeout = self._pyorchestrate_stop_timeout
            if stop_timeout is not None and self.a_type == "process":
                watch_parent(self, stop_timeout)
            self._handle_start()
            if self._attempt_key is not None:
                self._pyorchestrate_state.open(self.send_message)
            if self.state_events is not None:
                self.state_events.start_event.set()

            self._info()
            self.validate_config()
            self.plugin_manager.set_owner(self)
            self.plugin_manager.initialize_plugins(enforce_required=True)
            self._pyorchestrate_setup()

            capability_server = self._start_capability_server()
            self._handle_ready()
            if self.state_events is not None:
                self.state_events.ready_event.set()

            self.control_events.execute_event.wait()
            self.execute()
            if (
                self.control_events.stop_event.is_set()
                and not self._execution_completed
            ):
                outcome = AttemptOutcome(OutcomeKind.CANCELLED)
        except BaseException as error:
            if isinstance(error, AgentStoppingError):
                # The stop itself ended a Service call nobody caught. The event of the
                # stop may still be to come.
                outcome = AttemptOutcome(OutcomeKind.CANCELLED)
            else:
                outcome = AttemptOutcome.failure(error)
                self._report_runtime_failure(error)
            if not isinstance(error, Exception):
                raise
        finally:
            outcome, fatal_cleanup_error = self._finish_runtime(
                capability_server, outcome
            )
            writer = self._outcome_writer
            if writer is not None:
                try:
                    writer.publish(outcome)
                finally:
                    writer.close()
            if self._pyorchestrate_logs is not None:
                self._pyorchestrate_logs.close()
            if fatal_cleanup_error is not None:
                raise fatal_cleanup_error

    def _finish_runtime(
        self, server: CapabilityServer | None, outcome: AttemptOutcome
    ) -> tuple[AttemptOutcome, BaseException | None]:
        client = self._service_client
        # Stop capability work before the resources it may still be using.
        cleanup = (
            partial(self._pyorchestrate_stop_server, server) if server else None,
            partial(self._pyorchestrate_call, self.on_close),
            self._pyorchestrate_close,
            self._pyorchestrate_state.close,
            client.close if client is not None else None,
            partial(self.plugin_manager.finalize_plugins, raise_errors=True),
            self._handle_stop,
            self._pyorchestrate_link.close,
            self._release_log_file if self.a_type == "thread" else None,
        )
        fatal_error: BaseException | None = None
        for action in cleanup:
            if action is None:
                continue
            try:
                action()
            except BaseException as error:
                if outcome.kind is not OutcomeKind.FAILED:
                    outcome = AttemptOutcome.failure(error)
                    self._report_runtime_failure(error)
                if fatal_error is None and not isinstance(error, Exception):
                    fatal_error = error

        if self.state_events is not None:
            self.state_events.close_event.set()
        return outcome, fatal_error

    def _report_runtime_failure(self, error: BaseException) -> None:
        self.termination_status = (
            AgentTerminationStatus.ERROR
            if isinstance(error, ConfigValidationError)
            else AgentTerminationStatus.CRITICAL
        )
        if hasattr(self, "logger"):
            logs, log = self._pyorchestrate_logs, self.logger
            if logs is not None:
                log = logs.with_crash(log, error)
            kind = type(error).__name__
            log.error(f"[{self.name}] Lifecycle failed: {kind}: {error}")

    def _start_capability_server(self) -> Optional[CapabilityServer]:
        """
        Start serving capability requests, if there is anything to serve.

        Returns:
            The running server, or None when no orchestrator can ask for anything
            or the class declares no capability.
        """
        link = self._pyorchestrate_link
        if not link.connected or not collect_capabilities(type(self)):
            return None
        server = CapabilityServer(self, link.calls())
        server.start()
        return server

    def _handle_start(self):
        """
        Handles initialization when the agent starts.

        Notes:
            Override this method to implement custom initialization logic
            that should execute when the agent starts.

            Events are sent to the orchestrator for centralized event handling.
        """
        self.send_message(AgentStarted())

    def _handle_stop(self):
        """
        Handles cleanup when the agent is stopped.

        Events are sent to the orchestrator for centralized event handling.
        """
        self.send_message(AgentClosing())

    def _handle_ready(self):
        """
        Handles the agent's readiness state.

        Events are sent to the orchestrator for centralized event handling.
        """
        self.send_message(AgentReady())

    def _pyorchestrate_setup(self) -> None:
        """Call `setup`, then open what it did not ask the template to open."""
        self.control_events.setup_event.wait()
        self._pyorchestrate_in_setup = True
        try:
            self._pyorchestrate_call(self.setup)
        finally:
            self._pyorchestrate_in_setup = False
        self._pyorchestrate_open()

    # What runs the code of the user: a template with coroutines overrides them.

    def _pyorchestrate_call(self, hook: Callable[[], Any]) -> None:
        """Call `setup` or `on_close`."""
        hook()

    def _pyorchestrate_answer(
        self, method: Callable[..., Any], arguments: dict[str, Any]
    ) -> Any:
        """Call a capability, from the thread that serves them."""
        return method(**arguments)

    def _pyorchestrate_stop_server(self, server: CapabilityServer) -> None:
        """Stop serving capabilities, once the call in progress has ended."""
        server.stop()

    def _pyorchestrate_open(self) -> None:
        """Open what the template needs to work, unless it is open already."""

    def _pyorchestrate_close(self) -> None:
        """Close what the template opened, unless it is closed already."""

    def setup(self):
        """
        @template

        Performs initialization when the agent starts.

        Notes:
            Implement setup logic here. This method runs once before `execute`.

            - It starts when `control_events.setup_event` is set.
            - Triggers `state_events.ready_event` upon completion.
        """
        if self.control_events is not None:
            self.control_events.setup_event.wait()
        self._pyorchestrate_open()

    @abstractmethod
    def execute(self):
        """
        @abstractmethod
        Implements the agent's core logic.

        Notes:
            It starts when `control_events.execute_event` is set.
        """
        if self.control_events is not None:
            self.control_events.execute_event.wait()

    @final
    def stop(self):
        """
        @final

        Method to request the external stop of the agent.

        Notes:
            If you need to implement custom logic when the agent is being stopped, you can override the `on_stop` method.

        Warnings:
            Do not override this method.
        """
        self.on_stop()
        self.control_events.stop_event.set()

    def on_stop(self):
        """
        Called when the agent is asked to stop.

        Notes:
            It runs where `stop()` is called: when the orchestrator stops the
            agent, outside of it. For a process agent it works on a copy, in the
            orchestrator's process, which does not have what `setup()` opened.
            Release resources in `on_close()`, which runs in the agent at the end
            of every attempt.

            What that copy sends is dropped, with a warning on the console the
            first time: use `report_progress()` and `send_message()` in
            `on_close()`. `call_service()` raises `CapabilityError` there. A thread
            agent can send from here.
        """
        pass

    def on_close(self):
        """
        Performs final cleanup when the agent is closing.

        Notes:
            Override this method to implement custom cleanup logic
            that should execute during agent shutdown.
        """
        self._pyorchestrate_close()

    def _info(self) -> None:
        """
        Logs the agent configuration details.

        Returns:
            None
        """
        self.logger.debug(f"Config: logger_level: {self.config.logger_config.level}")

    def _validate_agent_class(self):
        """
        Validates self to ensure it has a valid 'a_type' attribute.

        Raises:
            ValueError: If the agent class does not have a valid 'a_type' attribute.
        """
        if not hasattr(self, "a_type") or self.a_type not in [
            "process",
            "thread",
        ]:
            raise ValueError(
                "Invalid agent type. Ensure the agent class has a valid 'a_type' attribute set to 'process' or 'thread'."
            )

    def send_message(self, msg: AgentMessage) -> None:
        """
        Sends a message to the orchestrator, without waiting for it.

        Once a process agent has started, only its own process can send. When the
        orchestrator stops the agent, `on_stop()` runs outside of it: what is sent
        there is dropped, with a warning on the console the first time. Send it
        from `on_close()` instead.

        Args:
            msg: One of the messages of an agent in `PyOrchestrate.core.messages`,
                for instance `Heartbeat()`. It is copied, so it has to be picklable.
                The orchestrator logs a warning for an object of any other class,
                and ignores it.
        """
        # The pid is None before the start, when the line has no other user yet.
        pid = self.pid if isinstance(self, BaseProcess) else None
        if pid not in (None, os.getpid()) and self._pyorchestrate_link.connected:
            # A copy: the agent may be writing on the line, from its own process.
            self._pyorchestrate_link = AgentLink()  # Leads nowhere: one warning only.
            logger.bind(name=self.name).warning(
                f"{type(msg).__name__} not sent: on_stop() of a process agent runs "
                "outside the agent. Send from on_close() instead. The next messages "
                "sent from here are dropped without a warning."
            )
        try:
            self._pyorchestrate_link.send(msg)
        except ValueError:
            # A quarantined thread can finish after its orchestrator shuts down.
            if not self._pyorchestrate_link.closed:
                raise


class BaseProcessAgent(BaseAgent, multiprocessing.Process, ABC):
    """
    BaseProcessAgent class.

    This class provides a common interface for agents that run in a separate process.

    Args:
        BaseAgent (_type_): BaseAgent class.
        multiprocessing (_type_): multiprocessing module.
        ABC (_type_): ABC module.
    """

    a_type: str = "process"

    def __init__(self, name: str | None = None, **kwargs):
        """
        BaseProcessAgent constructor.

        Args:
            name: The agent name.
        """
        multiprocessing.Process.__init__(self, name=name)
        BaseAgent.__init__(self, name=name, a_type="process", **kwargs)


class BaseThreadAgent(BaseAgent, threading.Thread, ABC):
    """
    BaseThreadAgent class.

    Args:
        BaseAgent (_type_): BaseAgent class.
        threading (_type_): threading module.
        ABC (_type_): ABC module."
    """

    a_type: str = "thread"

    def __init__(self, name: str | None = None, **kwargs):
        """
        BaseThreadAgent constructor.

        Args:
            name: The agent name.
        """
        threading.Thread.__init__(self, name=name, daemon=False)
        BaseAgent.__init__(self, name=name, a_type="thread", **kwargs)


class AgentProtocol(Protocol):
    """
    Protocol defining the required interface for agent implementations.

    This protocol specifies the methods and attributes that any agent
    implementation must provide.

    Notes:
        `config`, `plugin`, `ident` and `pid` are read-only members. An agent
        narrows `config` and `plugin` to its own inner `Config` and `Plugin`,
        and `threading.Thread` and `multiprocessing.Process` expose `ident` and
        `pid` as read-only properties: declared as plain settable attributes,
        no agent class satisfied the protocol, and passing one to `AgentEntry`
        failed type checking in user code.
    """

    a_type: str
    name: str
    daemon: bool
    termination_status: AgentTerminationStatus
    plugin_manager: PluginManager
    state_events: BaseAgent.StateEvents
    control_events: BaseAgent.ControlEvents
    start_time: float
    # plugins: dict[str, BaseClass.Plugin]

    @property
    def ident(self) -> int | None: ...

    @property
    def pid(self) -> int | None: ...

    @property
    def config(self) -> AgentConfig: ...

    @property
    def plugin(self) -> BaseClass.Plugin: ...

    def run(self) -> None: ...

    def setup(self) -> object: ...  # A coroutine, in an AsyncAgent.

    def execute(self) -> None: ...

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def join(self, timeout: float | None = None) -> None: ...

    def is_alive(self) -> bool: ...

    def validate_config(self) -> None: ...

    def on_stop(self) -> None: ...
