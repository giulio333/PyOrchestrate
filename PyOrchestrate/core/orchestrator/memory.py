import io
import multiprocessing
import os
import signal
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from multiprocessing import resource_tracker
from uuid import UUID, uuid4
from enum import Enum
from typing import TYPE_CHECKING, Dict, Literal, Optional, Type, Any

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.orchestrator.runtime_monitor import RuntimeAttempt
from PyOrchestrate.core.agent import BaseAgent, AgentProtocol
from PyOrchestrate.core.base import BaseClass
from PyOrchestrate.core.capabilities import CapabilitySpec, collect_capabilities
from PyOrchestrate.core.logs.line import LogSource
from PyOrchestrate.core.logs.outlet import LogTarget, logs_for
from PyOrchestrate.core.utilities.messaging import MessageChannel
from PyOrchestrate.core.utilities.process_event import ProcessEvent

if TYPE_CHECKING:
    from PyOrchestrate.core.workloads.state import WorkloadRef

# The orchestrator drives an agent through these three: `start()` when a worker
# slot opens, `is_alive()` on every reap pass and `join()` on teardown. None of
# them comes from `BaseAgent`, which carries the lifecycle hooks and nothing to
# run them with: they arrive with `multiprocessing.Process` or
# `threading.Thread`, that is, with a process or thread flavour.
_RUNTIME_MEMBERS = ("start", "join", "is_alive")


class _Forking(threading.local):
    """Whether this thread is starting an agent with a fork."""

    agent = False


_forking = _Forking()
_fork_lock = threading.Lock()
_inherited_stdin: list[Any] = []


@contextmanager
def _sigint_blocked(method: str) -> Iterator[None]:
    """
    Start a process that Ctrl+C does not reach.

    A terminal sends SIGINT to the whole foreground group, agents included. One
    killed by it skips `on_stop()` and dies in the middle of what it was doing.
    The process inherits the mask of the thread that starts it, so only the
    main program gets the signal, and stops the agents.
    """
    if not hasattr(signal, "pthread_sigmask"):  # Windows
        yield
        return
    if method != "fork":
        # Python 3.11 unblocks SIGINT in the thread that starts the tracker,
        # and the first agent would start it here.
        resource_tracker.ensure_running()
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


@contextmanager
def _start_guard(instance: AgentProtocol) -> Iterator[None]:
    """
    Start a process agent out of the reach of Ctrl+C, and fork one at a time.

    `multiprocessing` flushes stdout and stderr before it forks. A flush that
    has to wait for another writer can hold their lock while a second start
    forks, and that agent would then hang on its first line of output.
    """
    if instance.a_type != "process":
        yield
        return
    method = multiprocessing.get_start_method()
    with _sigint_blocked(method):
        if method != "fork":
            yield
            return
        with _fork_lock:
            _forking.agent = True
            try:
                yield
            finally:
                _forking.agent = False


def _clean_up_forked_agent() -> None:
    """
    Keep a forked agent from waiting for a lock that nobody will release.

    `multiprocessing` closes `sys.stdin` in the child before running the agent,
    and closing takes the lock of its buffer. When another thread of the parent
    was reading at the time of the fork, the child has the lock but not the
    thread that holds it. An empty stream is closed in its place.
    """
    global _fork_lock
    _fork_lock = threading.Lock()  # Held by this very start, or by a lost thread.
    if not _forking.agent:
        return
    # The forks made later by the agent itself are its own business.
    _forking.agent = False
    if sys.stdin is not None:
        # Kept, because finalizing it would take the same lock.
        _inherited_stdin.append(sys.stdin)
        sys.stdin = io.StringIO()


if hasattr(os, "register_at_fork"):  # Not on Windows, which has no fork.
    os.register_at_fork(after_in_child=_clean_up_forked_agent)


def _check_run_flavour(agent_class: Type[AgentProtocol]) -> None:
    """
    Refuse an agent class the orchestrator would not be able to drive.

    Args:
        agent_class: The class about to be registered.

    Raises:
        TypeError: If the class has no process or thread flavour.
    """
    missing = [
        member
        for member in _RUNTIME_MEMBERS
        if not callable(getattr(agent_class, member, None))
    ]
    if not missing:
        return

    raise TypeError(
        f"Agent class '{getattr(agent_class, '__name__', agent_class)}' has no run "
        f"flavour: it does not provide {', '.join(f'{name}()' for name in missing)}. "
        "Derive from a process or thread agent -- BaseProcessAgent, "
        "BaseThreadAgent, or one of the Looping, Periodic and Pool flavours -- "
        "rather than from BaseAgent, which defines the lifecycle hooks but no way "
        "to run them."
    )


def _queue_flavour(agent_class: Type[AgentProtocol]) -> Literal["process", "thread"]:
    """
    Tell which kind of queue can reach an instance of the class.

    The Looping, Periodic and Pool flavours set `a_type` per instance, not on
    the class, so the base class is what tells them apart. A process queue
    also works between threads, so it is the fallback for anything else.

    Args:
        agent_class: The registered agent class.

    Returns:
        `"thread"` for a `threading.Thread` subclass, `"process"` otherwise.
    """
    if isinstance(agent_class, type) and issubclass(agent_class, threading.Thread):
        return "thread"
    return "process"


class AgentLifecycleState(Enum):
    """Parent-process lifecycle state for an orchestrated agent entry."""

    REGISTERED = "registered"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    TERMINATED = "terminated"
    FAILED = "failed"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class AgentStartAttempt:
    """Identity of one prepared startup generation."""

    agent_name: str
    generation_id: int
    instance_id: UUID = field(default_factory=uuid4)
    deadline: float = float("inf")
    runtime: RuntimeAttempt = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "runtime", RuntimeAttempt(self.key, self.agent_name, self.deadline)
        )

    @property
    def key(self) -> AttemptKey:
        return AttemptKey(self.instance_id, self.generation_id)


class AgentEntry:
    """
    Metadata and instance of an admitted agent.

    The orchestrator creates one entry for each attempt of a workload and removes
    it once the agent has exited. Declare workloads with `Orchestrator.apply` and
    read their state with `Orchestrator.workload`.

    Attributes:
        agent_class (Type[BaseAgent]): The class of the agent.
        name (str): The name of the agent.
        control_events (BaseAgent.ControlEvents): Control events for the agent.
        state_events (BaseAgent.StateEvents): State events for the agent.
        config (Optional[BaseConfig]): Custom configuration for the agent.
        plugin (Optional[BasePlugin]): Custom plugin for the agent.
        kwargs (Any): Additional keyword arguments for the agent.
        instance (BaseAgent): The agent instance.
        capabilities (dict[str, CapabilitySpec]): The capabilities declared
            by the agent class, by name; empty when it declares none.

    """

    def __init__(
        self,
        agent_class: Type[AgentProtocol],
        name: str,
        control_events: Optional[BaseAgent.ControlEvents] = None,
        state_events: Optional[BaseAgent.StateEvents] = None,
        config: Optional[BaseClass.Config] = None,
        plugin: Optional[BaseClass.Plugin] = None,
        workload_ref: Optional["WorkloadRef"] = None,
        workload_revision: int | None = None,
        **kwargs: Any,
    ):
        self.agent_class = agent_class
        self.name = name
        self.config = config
        self.plugin = plugin
        self.kwargs = kwargs
        self._instance: Optional[AgentProtocol] = None
        self._instance_generation_id: int | None = None
        self._state = AgentLifecycleState.REGISTERED
        self._state_lock = threading.RLock()
        self._start_cancel_requested = threading.Event()
        self.instance_id = uuid4()
        self._generation_id = 0
        self._active_start_attempt: AgentStartAttempt | None = None
        self._stop_requested_generation_id: int | None = None
        # Raises TypeError on an invalid declaration, so a bad class is
        # refused at registration rather than at its first call.
        self.capabilities: dict[str, CapabilitySpec] = collect_capabilities(agent_class)
        self._capability_channel: MessageChannel | None = None
        self.service_replies: MessageChannel | None = None
        self._workload_ref = workload_ref
        self.workload_name = None if workload_ref is None else workload_ref.name
        self.workload_revision = workload_revision
        self.log_target: LogTarget | None = None
        """Where what the agent writes goes. None when it is not collected."""
        self.log_pool: LogSource | None = None
        """The pool this agent is a child of."""

        self.control_events = control_events
        self.state_events = state_events

    def workload_data(self) -> dict[str, object]:
        """Return what the history says about the workload, empty outside one."""
        if self._workload_ref is None:
            return {}
        return {
            "workload": self._workload_ref.name,
            "workload_id": self._workload_ref.id,
            "workload_type": self._workload_ref.kind,
            "revision": self.workload_revision,
        }

    @property
    def state(self) -> AgentLifecycleState:
        """Return the lifecycle state tracked by the orchestrator process."""
        with self._state_lock:
            return self._state

    def _transition_to(
        self,
        state: AgentLifecycleState,
        allowed_from: set[AgentLifecycleState],
    ) -> None:
        """Perform a validated parent-process lifecycle transition."""
        with self._state_lock:
            if self._state not in allowed_from:
                allowed = ", ".join(sorted(item.value for item in allowed_from))
                raise RuntimeError(
                    f"Agent '{self.name}' cannot transition from "
                    f"'{self._state.value}' to '{state.value}'; "
                    f"expected one of: {allowed}."
                )
            self._state = state

    def _prepare_start(self, deadline: float = float("inf")) -> AgentStartAttempt:
        """Allocate and enter one startup attempt atomically."""
        with self._state_lock:
            allowed = {
                AgentLifecycleState.REGISTERED,
                AgentLifecycleState.TERMINATED,
                AgentLifecycleState.FAILED,
            }
            if self._state not in allowed:
                expected = ", ".join(sorted(item.value for item in allowed))
                raise RuntimeError(
                    f"Agent '{self.name}' cannot transition from "
                    f"'{self._state.value}' to "
                    f"'{AgentLifecycleState.STARTING.value}'; "
                    f"expected one of: {expected}."
                )
            if self._instance is not None and self._instance.is_alive():
                raise RuntimeError(
                    f"Cannot prepare agent '{self.name}' while it is alive."
                )

            self._generation_id += 1
            attempt = AgentStartAttempt(
                self.name, self._generation_id, self.instance_id, deadline
            )
            # A dead previous generation is no longer the instance owned by
            # this attempt. Constructor failures must therefore leave no
            # current instance to clean up.
            self._instance = None
            self._instance_generation_id = None
            self._active_start_attempt = attempt
            self._stop_requested_generation_id = None
            self._start_cancel_requested.clear()
            self._state = AgentLifecycleState.STARTING
            return attempt

    def _validate_attempt_unlocked(self, attempt: AgentStartAttempt) -> None:
        if attempt.agent_name != self.name or self._active_start_attempt != attempt:
            raise RuntimeError(
                f"Startup attempt {attempt.generation_id} is not active "
                f"for agent '{self.name}'."
            )

    def _transition_attempt_to(
        self,
        attempt: AgentStartAttempt,
        state: AgentLifecycleState,
        allowed_from: set[AgentLifecycleState],
    ) -> None:
        """Transition only when ``attempt`` still owns this entry."""
        with self._state_lock:
            self._validate_attempt_unlocked(attempt)
            if self._state not in allowed_from:
                allowed = ", ".join(sorted(item.value for item in allowed_from))
                raise RuntimeError(
                    f"Agent '{self.name}' attempt {attempt.generation_id} "
                    f"cannot transition from '{self._state.value}' to "
                    f"'{state.value}'; expected one of: {allowed}."
                )
            self._state = state

    def _request_stop(
        self,
        key: AttemptKey | None = None,
    ) -> tuple[AgentLifecycleState, AgentStartAttempt | None]:
        """Atomically cancel the current attempt and enter a stop state."""
        with self._state_lock:
            previous = self._state
            attempt = self._active_start_attempt
            if key is not None and (attempt is None or attempt.key != key):
                return previous, None
            if attempt is not None:
                attempt.runtime.stop_requested.set()
            if previous is AgentLifecycleState.REGISTERED:
                self._state = AgentLifecycleState.TERMINATED
            elif previous is AgentLifecycleState.STARTING:
                self._start_cancel_requested.set()
                self._state = AgentLifecycleState.STOPPING
            elif previous in {
                AgentLifecycleState.RUNNING,
                AgentLifecycleState.QUARANTINED,
            }:
                self._state = AgentLifecycleState.STOPPING
            return previous, attempt

    def _attempt_cancel_requested(self, attempt: AgentStartAttempt) -> bool:
        with self._state_lock:
            self._validate_attempt_unlocked(attempt)
            return self._start_cancel_requested.is_set()

    @property
    def current_attempt(self) -> AgentStartAttempt | None:
        with self._state_lock:
            return self._active_start_attempt

    @property
    def current_attempt_key(self) -> AttemptKey | None:
        attempt = self.current_attempt
        return attempt.key if attempt is not None else None

    @property
    def generation_id(self) -> int:
        """Return the generation assigned to the current instance."""
        with self._state_lock:
            return self._generation_id

    @property
    def capability_channel(self) -> MessageChannel | None:
        """Capability request queue of the current generation.

        None until a generation is created, and always for a class that
        declares no capability.
        """
        with self._state_lock:
            return self._capability_channel

    @property
    def stop_requested(self) -> bool:
        """Whether the orchestrator requested a stop for this generation."""
        with self._state_lock:
            return self._stop_requested_generation_id == self._generation_id

    @property
    def is_initialized(self) -> bool:
        """Return whether the concrete thread/process instance exists."""
        with self._state_lock:
            return self._instance is not None

    def _has_instance(self, attempt: AgentStartAttempt) -> bool:
        """Return whether ``attempt`` owns the current concrete instance."""
        with self._state_lock:
            return (
                self._active_start_attempt == attempt
                and self._instance is not None
                and self._instance_generation_id == attempt.generation_id
            )

    def log_source(self, key: AttemptKey) -> LogSource:
        """Return who writes the lines of an attempt."""
        instance, generation = str(key.instance_id), key.generation
        pool = self.log_pool
        if pool is None:
            return LogSource(self.name, self.workload_name, instance, generation)
        name = f"{pool.agent}/{self.name}"
        outermost = pool.pool or pool.agent
        return LogSource(name, pool.workload, instance, generation, outermost)

    @property
    def instance(self) -> AgentProtocol:
        """
        Get the agent instance.

        Notes:
            An entry only has an instance once a startup attempt created one, so
            a registered or queued agent has none. Use `is_initialized` to check
            before reading this.

            The guard used to be an `assert`, which `python -O` strips: the
            property then returned `None`, turning a clear failure here into an
            `AttributeError` somewhere further away.

        Returns:
            BaseAgent: The agent instance.

        Raises:
            RuntimeError: If the agent has no instance yet.
        """
        if self._instance is None:
            raise RuntimeError(
                f"Agent '{self.name}' has no instance yet: it is "
                f"'{self.state.value}' and has not been started."
            )
        return self._instance

    def _start_instance(self, attempt: AgentStartAttempt | None = None) -> bool:
        """Start only if ``attempt`` is still authoritative and uncancelled."""
        with self._state_lock:
            resolved = attempt or self._active_start_attempt
            if resolved is None:
                raise RuntimeError(
                    f"Agent '{self.name}' has no initialized startup attempt."
                )
            self._validate_attempt_unlocked(resolved)
            if attempt is not None:
                if (
                    self._state is not AgentLifecycleState.STARTING
                    or self._start_cancel_requested.is_set()
                    or resolved.runtime.expired
                ):
                    return False
            if (
                self._instance is None
                or self._instance_generation_id != resolved.generation_id
            ):
                raise RuntimeError(
                    f"Agent '{self.name}' attempt {resolved.generation_id} "
                    "has no matching instance."
                )
            instance = self._instance
            resolved.runtime.committed = True
        try:
            with _start_guard(instance):
                instance.start()
        finally:
            resolved.runtime.close_parent_writer()
        return True

    def _stop_instance(self, attempt: AgentStartAttempt | None = None) -> bool:
        """Claim and request stop at most once for one generation."""
        with self._state_lock:
            resolved = attempt or self._active_start_attempt
            if (
                resolved is None
                or self._instance is None
                or self._instance_generation_id != resolved.generation_id
                or self._active_start_attempt != resolved
                or self._stop_requested_generation_id == resolved.generation_id
            ):
                return False
            self._stop_requested_generation_id = resolved.generation_id
            instance = self._instance

        instance.stop()
        return True

    def _signal_stop(self, attempt: AgentStartAttempt) -> None:
        with self._state_lock:
            if (
                self._active_start_attempt == attempt
                and self.control_events is not None
            ):
                self.control_events.stop_event.set()

    def _join_instance(
        self,
        timeout: float | None = None,
        attempt: AgentStartAttempt | None = None,
    ) -> bool:
        """Join only the instance belonging to ``attempt``."""
        with self._state_lock:
            resolved = attempt or self._active_start_attempt
            if (
                resolved is None
                or self._instance is None
                or self._instance_generation_id != resolved.generation_id
                or self._active_start_attempt != resolved
            ):
                return False
            instance = self._instance

        instance.join(timeout=timeout)
        return True

    @property
    def start_cancel_requested(self) -> bool:
        """Return whether startup cancellation was requested."""
        return self._start_cancel_requested.is_set()

    def is_alive(self, attempt: AgentStartAttempt | None = None) -> bool:
        """
        Check if the agent instance is alive.

        Returns:
            bool: True if the agent instance is alive, False otherwise.
        """
        with self._state_lock:
            if self._instance is None:
                return False
            if attempt is not None and (
                self._active_start_attempt != attempt
                or self._instance_generation_id != attempt.generation_id
            ):
                return False
            instance = self._instance
        return instance.is_alive()

    def status(self) -> str:
        """
        Get agent status.

        Notes:
            The status is a string containing the following information:

            - Whether the agent is alive.
            - Whether the agent is a daemon.
            - The agent's ident (if it is a process).
            - The agent's PID (if it is a process).

        Returns:
            str: Agent status.
        """

        if not self.is_initialized:
            return (
                f"{self.name} -> state: {self.state.value} alive: False "
                "daemon: False ident: None pid: None"
            )

        if self.instance.a_type == "process":
            alive: bool = self.instance.is_alive()
            daemon: bool = self.instance.daemon
            ident: int | None = self.instance.ident
            pid: int | None = self.instance.pid
        elif self.instance.a_type == "thread":
            alive = self.instance.is_alive()
            daemon = self.instance.daemon
            ident = None
            pid = None
        else:
            raise ValueError("Unknown agent type.")

        return f"{self.instance.name} -> alive: {alive} daemon: {daemon} ident: {ident} pid: {pid}"

    def _initialize_instance(self, attempt: AgentStartAttempt | None = None) -> bool:
        """
        Create agent instance.

        Notes:
            - If custom agent configuration is not provided, the default
                configuration will be used (agent_class.Config).
            - If custom agent plugin is not provided, the default plugin will
                be used (agent_class.Plugin).

        Returns:
            None
        """
        lifecycle_owned = attempt is not None
        with self._state_lock:
            if attempt is None:
                if self._instance is not None and self._instance.is_alive():
                    raise RuntimeError(
                        f"Cannot initialize agent '{self.name}' while it is alive."
                    )
                self._generation_id += 1
                attempt = AgentStartAttempt(
                    self.name, self._generation_id, self.instance_id
                )
                self._instance = None
                self._instance_generation_id = None
                self._active_start_attempt = attempt
                self._stop_requested_generation_id = None
            else:
                self._validate_attempt_unlocked(attempt)
                if (
                    self._state is not AgentLifecycleState.STARTING
                    or self._start_cancel_requested.is_set()
                ):
                    return False

            params: dict[str, Any] = dict()
            params["name"] = self.name
            params["config"] = self.config
            params["plugin"] = self.plugin
            params["control_events"] = self.control_events
            params["state_events"] = self.state_events
            if lifecycle_owned and attempt.generation_id > 1:
                params["state_events"] = None
                if self.control_events is not None:
                    event_type = (
                        threading.Event
                        if _queue_flavour(self.agent_class) == "thread"
                        else ProcessEvent
                    )
                    # Setup and execute gates may be shared by design. Stop
                    # belongs to this attempt even if the old hook is still running.
                    params["control_events"] = BaseAgent.ControlEvents(
                        self.control_events.setup_event,
                        self.control_events.execute_event,
                        event_type(),
                    )
            params.update(self.kwargs)
            # Lifecycle identity is owned by the entry and cannot be
            # overridden through registration kwargs.
            params["generation_id"] = attempt.generation_id

            # One request queue per generation, so requests left for a dead
            # generation never reach the next one. The key is only passed to
            # a class with capabilities: a user __init__ without **kwargs
            # would reject it.
            previous_channel = self._capability_channel
            self._capability_channel = None
            if self.capabilities:
                self._capability_channel = MessageChannel(
                    _queue_flavour(self.agent_class)
                )
                params["capability_channel"] = self._capability_channel

        if previous_channel is not None:
            # The orchestrator writes to this queue: discard() does not wait
            # on requests the dead generation never read.
            previous_channel.discard()

        # Agent constructors may perform user-defined, blocking work. Keep that
        # work outside the entry lock so a concurrent stop can cancel startup.
        instance = self.agent_class(**params)
        if lifecycle_owned:
            attempt.runtime.handle = instance
            if isinstance(instance, BaseAgent):
                instance._outcome_writer = attempt.runtime.open_outcome(
                    process=instance.a_type == "process"
                )
                instance._attempt_key = attempt.key
                if self.log_target is not None:
                    instance._pyorchestrate_logs = logs_for(
                        self.log_target,
                        self.log_source(attempt.key),
                        process=instance.a_type == "process",
                    )
                if self.workload_name is not None:
                    self.service_replies = MessageChannel(
                        _queue_flavour(self.agent_class)
                    )
                    instance._service_replies = self.service_replies

        with self._state_lock:
            self._validate_attempt_unlocked(attempt)
            self._instance = instance
            self._instance_generation_id = attempt.generation_id

            # Keep the entry and concrete instance on the same event objects.
            # This also makes startup timeout protection work when callers rely
            # on the agent's default event containers.
            self.control_events = getattr(
                instance, "control_events", self.control_events
            )
            self.state_events = getattr(instance, "state_events", self.state_events)
            if self.state_events:
                self.state_events.start_event.clear()
                self.state_events.ready_event.clear()
                self.state_events.close_event.clear()
            if self.control_events:
                self.control_events.stop_event.clear()
            return (
                self._state is AgentLifecycleState.STARTING
                and not self._start_cancel_requested.is_set()
                if lifecycle_owned
                else True
            )

    def __str__(self):
        return self.name

    def __repr__(self):
        return f"<AgentEntry: {self.name}>"


class OMemory:
    """Track currently admitted runtime entries for lifecycle and routing."""

    def __init__(self) -> None:
        # Map from agent name to its `AgentEntry` object
        self._agents: Dict[str, AgentEntry] = {}

    @property
    def agents(self) -> list[AgentEntry]:
        """
        Return the list of all `AgentEntry` objects.

        These objects contain all the information needed to manage an agent.

        Returns:
            list[AgentEntry]: List of all agents.
        """
        return list(self._agents.values())

    def add_agent(
        self,
        agent_class: Type[AgentProtocol],
        name: str,
        custom_config: Optional[BaseClass.Config] = None,
        custom_plugin: Optional[BaseClass.Plugin] = None,
        control_events: Optional[BaseAgent.ControlEvents] = None,
        state_events: Optional[BaseAgent.StateEvents] = None,
        workload_ref: Optional["WorkloadRef"] = None,
        workload_revision: int | None = None,
        **kwargs: Any,
    ) -> AgentEntry:
        """
        Store an agent in the orchestrator memory.

        Data will be stored as an `AgentEntry` object, which contains metadata and the agent instance. The agent will be
        initialized and its control events will be set to ready by default.

        Notes:
            Every agent has a set of events that can be used to control its lifecycle. By default, all `ControlEvents` are
            set to ready. If no custom events are provided, the default events will be created.

            Events from agents are handled centrally by the orchestrator's event manager.
            Agents communicate with the orchestrator via message channel.

        Args:
            agent_class (Type[BaseAgent]): The class of the agent to store.
            name (str): The name of the agent.
            custom_config (BaseConfig, optional): Custom configuration for the agent. Defaults to None.
            custom_plugin (BasePlugin, optional): Custom plugin for the agent. Defaults to None.
            control_events (BaseAgent.ControlEvents, optional): Control events for the agent. Defaults to None.
            state_events (BaseAgent.StateEvents, optional): State events for the agent. Defaults to None.
            workload_ref (WorkloadRef, optional): The workload the agent is launched for. Defaults to None.
            workload_revision (int, optional): Template revision it is launched from. Defaults to None.
            kwargs (Any): Additional keyword arguments for the agent.

        Returns:
            AgentEntry: The `AgentEntry` object corresponding to the stored agent.

        Raises:
            TypeError: If `agent_class` has no process or thread flavour, and
                therefore cannot be started, joined or polled for liveness.
            ValueError: If the agent already exists.
        """

        _check_run_flavour(agent_class)

        if name in self._agents:
            raise ValueError(f"Agent '{name}' already exists.")

        entry = AgentEntry(
            agent_class=agent_class,
            name=name,
            control_events=control_events,
            state_events=state_events,
            config=custom_config,
            plugin=custom_plugin,
            workload_ref=workload_ref,
            workload_revision=workload_revision,
            **kwargs,
        )
        self._agents[name] = entry

        return entry

    def remove_agent(self, name: str) -> None:
        self._agents.pop(name, None)

    def get_agent(self, name: str) -> AgentEntry | None:
        """
        Get the `AgentEntry` object corresponding to the provided name.

        Args:
            name (str): The name of the agent to retrieve.

        Returns:
            AgentEntry | None: The `AgentEntry` object corresponding to the provided name, or None if not found.

        Raises:
            ValueError: If the agent is not found.
        """
        return self._agents.get(name)

    def __str__(self):
        return f"<OrchestratorMemory: {len(self._agents)} agents.>"
