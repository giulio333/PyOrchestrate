"""Agent lifecycle management for registration, startup, and termination."""

import os
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

import psutil

from PyOrchestrate.core.base.exceptions import NonRecoverableException
from PyOrchestrate.core.attempt import AttemptKey, AttemptOutcome, OutcomeKind
from PyOrchestrate.core.orchestrator.runtime_monitor import RuntimeMonitor
from PyOrchestrate.core.agent.base_agent import BaseAgent, AgentProtocol
from PyOrchestrate.core.base.base import BaseClass
from PyOrchestrate.core.orchestrator.memory import (
    OMemory,
    AgentEntry,
    AgentLifecycleState,
    AgentStartAttempt,
)
from PyOrchestrate.core.utilities.messaging import MessageSender

if TYPE_CHECKING:
    from PyOrchestrate.core.workloads.state import WorkloadRef


class LifecycleStartStatus(Enum):
    """Outcome of one authoritative lifecycle startup attempt."""

    STARTED = "started"
    CANCELLED = "cancelled"
    FAILED_CLEAN = "failed_clean"
    FAILED_LIVE = "failed_live"


@dataclass(frozen=True)
class LifecycleStartResult:
    """Typed result returned by :meth:`AgentLifecycleManager.start_agent`."""

    status: LifecycleStartStatus
    reason: str | None = None
    retry: bool = True

    @property
    def started(self) -> bool:
        return self.status is LifecycleStartStatus.STARTED


def _started_by(pid: int | None) -> list[psutil.Process]:
    """Return the processes that ``pid`` started and Ctrl+C was meant for."""
    if pid is None or not hasattr(os, "getpgid"):  # Windows
        return []
    started: list[psutil.Process] = []
    with suppress(psutil.Error, OSError):
        group = os.getpgid(pid)
        for process in psutil.Process(pid).children(recursive=True):
            with suppress(OSError):
                if os.getpgid(process.pid) == group:
                    started.append(process)
    return started


def _terminate(instance: Any) -> None:
    """Terminate a process agent and the processes it started.

    A terminated agent cannot end them itself, and the agents of a pool ignore
    Ctrl+C: they would outlive the program. A process in a group of its own is
    left alone, being meant to stay.
    """
    started = _started_by(getattr(instance, "pid", None))
    instance.terminate()
    for process in started:
        with suppress(psutil.Error):
            process.terminate()


class AgentLifecycleManager:
    """Authoritative owner of agent lifecycle state transitions."""

    _FAILED_START_CLEANUP_TIMEOUT = 2.0
    _START_WAIT_POLL_INTERVAL = 0.05

    def __init__(
        self,
        memory: OMemory,
        config: BaseClass.Config,
        logger,
        before_start: Callable[[str, int], None] | None = None,
    ):
        self.memory = memory
        self.config = config
        self.logger = logger
        self.before_start = before_start
        self.monitor = RuntimeMonitor()
        self.on_prepared: Callable[[str, AttemptKey], None] | None = None
        self.on_stop_requested: Callable[[str, AttemptKey], None] | None = None
        # Registration mutates shared memory. Blocking lifecycle operations
        # intentionally do not hold this manager-wide lock.
        self._lock = threading.RLock()

    def register_agent(
        self,
        agent_class: type[AgentProtocol],
        name: str,
        custom_config: BaseClass.Config | None = None,
        custom_plugin: BaseClass.Plugin | None = None,
        control_events: BaseAgent.ControlEvents | None = None,
        state_events: BaseAgent.StateEvents | None = None,
        msg_channel: MessageSender | None = None,
        workload_ref: "WorkloadRef | None" = None,
        workload_revision: int | None = None,
        **kwargs,
    ) -> AgentEntry:
        """Register an agent without creating its concrete instance."""
        with self._lock:
            agent_entry = self.memory.add_agent(
                agent_class=agent_class,
                name=name,
                custom_config=custom_config,
                custom_plugin=custom_plugin,
                control_events=control_events,
                state_events=state_events,
                msg_channel=msg_channel,
                workload_ref=workload_ref,
                workload_revision=workload_revision,
                **kwargs,
            )
        self.logger.debug(f"Agent '{name}' registered.")
        return agent_entry

    def prepare_start(self, agent_name: str) -> AgentStartAttempt:
        """Prepare a non-blocking startup attempt for scheduler ownership."""
        deadline = time.monotonic() + self.config.agent_start_timeout
        attempt = self.get_agent(agent_name)._prepare_start(deadline)
        self.monitor.track(attempt.runtime)
        if self.on_prepared is not None:
            self.on_prepared(agent_name, attempt.key)
        return attempt

    def launch(self, attempt: AgentStartAttempt, inputs, observe) -> None:
        """Run input copying, construction and startup outside the controller."""

        def run():
            try:
                entry = self.get_agent(attempt.agent_name)
                try:
                    entry.config, entry.plugin = inputs()
                except BaseException as error:
                    self.abandon_start(attempt, error)
                    return
                if self.execute_start(attempt.agent_name, attempt).started:
                    observe(attempt.key, active=True)
            except BaseException as error:
                self.logger.error(f"Startup of '{attempt.agent_name}' raised: {error}")

        try:
            threading.Thread(
                target=run, name=f"Launch:{attempt.agent_name}", daemon=True
            ).start()
        except BaseException as error:
            self.abandon_start(attempt, error)

    def execute_start(
        self,
        agent_name: str,
        attempt: AgentStartAttempt,
    ) -> LifecycleStartResult:
        """Create and start one prepared generation with bounded acknowledgement."""
        outcome: AttemptOutcome | None = None
        try:
            result = self._execute_start(agent_name, attempt)
            if result.status is LifecycleStartStatus.CANCELLED:
                outcome = AttemptOutcome(OutcomeKind.CANCELLED)
            elif not result.started and not attempt.runtime.exited_before_ack:
                outcome = AttemptOutcome(
                    OutcomeKind.FAILED, result.reason, result.retry
                )
            return result
        except BaseException as error:
            outcome = AttemptOutcome.failure(error)
            raise
        finally:
            attempt.runtime.settle(outcome)

    def abandon_start(self, attempt: AgentStartAttempt, error: BaseException) -> None:
        """Settle an attempt whose launcher could not be dispatched."""
        attempt.runtime.settle(AttemptOutcome.failure(error))

    def _execute_start(
        self, agent_name: str, attempt: AgentStartAttempt
    ) -> LifecycleStartResult:
        agent = self.get_agent(agent_name)
        if result := self._interrupted_start(agent, attempt):
            return result
        try:
            if not agent._initialize_instance(attempt):
                return self._finish_failed_start(agent, attempt, cancelled=True)
            if result := self._interrupted_start(agent, attempt):
                return result
            if self.before_start:
                self.before_start(agent_name, attempt.generation_id)
            if not agent._start_instance(attempt):
                return self._interrupted_start(
                    agent, attempt
                ) or self._finish_failed_start(agent, attempt, cancelled=True)
        except Exception as error:
            said = f"{type(error).__name__}: {error}"
            self.logger.error(f"Failed to start agent '{agent_name}': {said}")
            return self._finish_failed_start(
                agent,
                attempt,
                reason=said,
                retry=not isinstance(error, NonRecoverableException),
            )

        start_event = agent.state_events.start_event if agent.state_events else None
        deadline = attempt.deadline
        while start_event and not start_event.is_set():
            if agent._attempt_cancel_requested(attempt):
                return self._finish_failed_start(agent, attempt, cancelled=True)
            if not agent.is_alive(attempt):
                if start_event.is_set():
                    break
                agent._transition_attempt_to(
                    attempt,
                    AgentLifecycleState.FAILED,
                    {AgentLifecycleState.STARTING, AgentLifecycleState.STOPPING},
                )
                attempt.runtime.exited_before_ack = True
                return LifecycleStartResult(
                    LifecycleStartStatus.FAILED_CLEAN,
                    "runtime exited before startup acknowledgement",
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                reason = (
                    f"startup acknowledgement timed out after "
                    f"{self.config.agent_start_timeout}s"
                )
                self.logger.error(f"Agent '{agent_name}' {reason}.")
                return self._finish_failed_start(agent, attempt, reason=reason)
            start_event.wait(min(self._START_WAIT_POLL_INTERVAL, remaining))

        if result := self._interrupted_start(agent, attempt):
            return result

        try:
            agent._transition_attempt_to(
                attempt,
                AgentLifecycleState.RUNNING,
                {AgentLifecycleState.STARTING},
            )
        except RuntimeError:
            if agent._attempt_cancel_requested(attempt):
                return self._finish_failed_start(agent, attempt, cancelled=True)
            raise

        self.logger.info(f"Agent '{agent_name}' started successfully.")
        return LifecycleStartResult(LifecycleStartStatus.STARTED)

    def _interrupted_start(
        self, agent: AgentEntry, attempt: AgentStartAttempt
    ) -> LifecycleStartResult | None:
        if agent._attempt_cancel_requested(attempt):
            return self._finish_failed_start(agent, attempt, cancelled=True)
        if attempt.runtime.expired:
            return self._finish_failed_start(agent, attempt, reason="startup timed out")
        return None

    def start_agent(self, agent_name: str) -> LifecycleStartResult:
        """Prepare and execute a fresh generation without scheduler accounting."""
        attempt = self.prepare_start(agent_name)
        return self.execute_start(agent_name, attempt)

    def restart_agent(self, agent_name: str) -> LifecycleStartResult:
        """Restart through the same guarded startup path as a first start."""
        return self.start_agent(agent_name)

    def _finish_failed_start(
        self,
        agent: AgentEntry,
        attempt: AgentStartAttempt,
        *,
        cancelled: bool = False,
        reason: str | None = None,
        retry: bool = True,
    ) -> LifecycleStartResult:
        try:
            cleaned = self._cleanup_failed_start(agent, attempt)
        except Exception as cleanup_error:
            # Unknown cleanup errors must be treated conservatively: releasing
            # ownership could make a live instance invisible to the scheduler.
            self.logger.exception(
                f"Unexpected cleanup failure for agent '{agent.name}': "
                f"{cleanup_error}"
            )
            try:
                cleaned = not agent.is_alive(attempt)
            except Exception:
                cleaned = False
        current = agent.state
        allowed = {
            AgentLifecycleState.STARTING,
            AgentLifecycleState.STOPPING,
            AgentLifecycleState.QUARANTINED,
        }

        if not cleaned:
            if current is not AgentLifecycleState.QUARANTINED:
                agent._transition_attempt_to(
                    attempt,
                    AgentLifecycleState.QUARANTINED,
                    allowed,
                )
            return LifecycleStartResult(
                LifecycleStartStatus.FAILED_LIVE,
                reason or "agent remained alive after startup cleanup",
            )

        target = (
            AgentLifecycleState.TERMINATED if cancelled else AgentLifecycleState.FAILED
        )
        if current in allowed:
            agent._transition_attempt_to(attempt, target, allowed)
        return LifecycleStartResult(
            (
                LifecycleStartStatus.CANCELLED
                if cancelled
                else LifecycleStartStatus.FAILED_CLEAN
            ),
            reason,
            retry,
        )

    def _cleanup_failed_start(
        self,
        agent: AgentEntry,
        attempt: AgentStartAttempt,
    ) -> bool:
        """Attempt bounded cleanup and report whether no live instance remains."""
        if not attempt.runtime.committed or not agent._has_instance(attempt):
            return True

        self._stop_instance(agent, attempt)

        try:
            agent._join_instance(
                timeout=self._FAILED_START_CLEANUP_TIMEOUT,
                attempt=attempt,
            )
        except Exception as join_error:
            self.logger.error(
                f"Failed to join agent '{agent.name}' after startup failure: "
                f"{join_error}"
            )

        if not agent.is_alive(attempt):
            return True

        instance = agent.instance
        terminate = getattr(instance, "terminate", None)
        if callable(terminate) and instance.a_type == "process":
            self.logger.warning(
                f"Force-terminating failed process agent '{agent.name}'."
            )
            try:
                _terminate(instance)
                agent._join_instance(
                    timeout=self._FAILED_START_CLEANUP_TIMEOUT,
                    attempt=attempt,
                )
            except Exception as terminate_error:
                self.logger.error(
                    f"Failed to force-terminate process agent '{agent.name}': "
                    f"{terminate_error}"
                )

        if agent.is_alive(attempt):
            self.logger.critical(
                f"Agent '{agent.name}' is still alive and has been quarantined."
            )
            return False
        return True

    def request_stop(self, key: AttemptKey) -> None:
        """Request stop only for the specified runtime attempt."""
        attempt = self.monitor.get(key)
        if attempt is not None:
            self.stop_agent(attempt.agent_name, key, background=True)

    def stop_agent(
        self,
        agent_name: str,
        key: AttemptKey | None = None,
        *,
        background: bool = False,
    ) -> None:
        """Record cancellation before asking a live instance to stop."""
        agent = self.get_agent(agent_name)
        state, attempt = agent._request_stop(key)
        if attempt is None or state not in {
            AgentLifecycleState.STARTING,
            AgentLifecycleState.RUNNING,
            AgentLifecycleState.QUARANTINED,
        }:
            return

        if self.on_stop_requested is not None:
            self.on_stop_requested(agent_name, attempt.key)

        if not background:
            self._stop_instance(agent, attempt)
            return
        try:
            threading.Thread(
                target=self._stop_instance,
                args=(agent, attempt),
                name=f"Stop:{agent_name}",
                daemon=True,
            ).start()
        except RuntimeError as error:
            # Out of threads. The stop is already recorded, so nobody would ask
            # again. on_stop() is skipped: it is user code and could block here.
            self.logger.error(f"Stopping '{agent_name}' without on_stop(): {error}")
            agent._signal_stop(attempt)

    def terminate_later(self, agent_name: str, key: AttemptKey) -> None:
        """Terminate a process that ignores its stop for ``agent_stop_timeout``.

        A thread cannot be terminated: it keeps its slot until it returns.
        """
        agent = self.get_agent(agent_name)
        attempt = agent.current_attempt
        if attempt is None or attempt.key != key:
            return

        def wait_and_terminate() -> None:
            deadline = time.monotonic() + self.config.agent_stop_timeout
            attempt.runtime.settled.wait(self.config.agent_stop_timeout)
            while agent.is_alive(attempt) and time.monotonic() < deadline:
                time.sleep(0.05)
            handle = attempt.runtime.handle
            if handle is None or not agent.is_alive(attempt):
                return
            if handle.a_type != "process":
                self.logger.error(
                    f"Thread agent '{agent_name}' ignores its stop and keeps its slot"
                )
                return
            self.logger.warning(
                f"Force-terminating process agent '{agent_name}', which did not stop."
            )
            try:
                _terminate(handle)
            except Exception as error:
                self.logger.error(f"Failed to terminate '{agent_name}': {error}")

        threading.Thread(
            target=wait_and_terminate, name=f"Terminate:{agent_name}", daemon=True
        ).start()

    def _stop_instance(self, agent: AgentEntry, attempt: AgentStartAttempt) -> None:
        try:
            if agent.is_alive(attempt):
                agent._stop_instance(attempt)
        except Exception as error:
            kind = type(error).__name__
            self.logger.error(f"Failed to stop '{agent.name}': {kind}: {error}")
        # Never strand the cooperative stop event if a stop hook raises.
        finally:
            agent._signal_stop(attempt)

    def stop_all(self, *, background: bool = False) -> None:
        """Request stop for every registered agent."""
        errors: list[Exception] = []
        for agent in self.memory.agents:
            try:
                self.stop_agent(agent.name, background=background)
            except Exception as error:
                errors.append(error)
                self.logger.error(f"Failed to stop agent '{agent.name}': {error}")
        if errors:
            raise ExceptionGroup("Failed to stop one or more agents", errors)

    def shutdown_all(
        self, timeout: float | None = None, *, request_stop: bool = True
    ) -> list[str]:
        """Stop every agent, wait for termination, and escalate on survivors.

        Unlike :meth:`stop_all`, which only requests cooperative termination,
        this is the blocking path used when the orchestrator itself is going
        down: agents must be gone before channels and plugins are torn down.

        Args:
            timeout: Overall budget in seconds for the cooperative wait. The
                budget is shared by all agents. ``None`` waits indefinitely.

        Returns:
            list[str]: Names of the agents that are still alive afterwards.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        if request_stop:
            try:
                self.stop_all(background=True)
            except ExceptionGroup:
                pass

        survivors: list[str] = []
        for agent in self.memory.agents:
            if not self._finish_shutdown(agent, deadline):
                survivors.append(agent.name)
        return survivors

    def _finish_shutdown(self, agent: AgentEntry, deadline: float | None) -> bool:
        attempt = agent.current_attempt
        if attempt is None:
            return True

        def remaining() -> float | None:
            return None if deadline is None else max(0.0, deadline - time.monotonic())

        if not attempt.runtime.settled.wait(remaining()):
            return False
        if agent.is_alive(attempt):
            try:
                agent._join_instance(timeout=remaining(), attempt=attempt)
            except Exception as error:
                self.logger.error(f"Failed to join '{agent.name}': {error}")
        if agent.is_alive(attempt) and not self._escalate_shutdown(agent):
            return False
        self._mark_entry_terminated(agent, attempt.key)
        return True

    def _escalate_shutdown(self, agent: AgentEntry) -> bool:
        """Force-terminate a surviving agent and report whether it is gone."""
        instance = agent.instance
        terminate = getattr(instance, "terminate", None)
        if callable(terminate) and instance.a_type == "process":
            self.logger.warning(
                f"Force-terminating process agent '{agent.name}' during shutdown."
            )
            try:
                _terminate(instance)
                agent._join_instance(timeout=self._FAILED_START_CLEANUP_TIMEOUT)
            except Exception as error:
                self.logger.error(
                    f"Failed to force-terminate process agent '{agent.name}': {error}"
                )

        if not agent.is_alive():
            return True

        self.logger.critical(
            f"Agent '{agent.name}' did not terminate during shutdown "
            "and has been quarantined."
        )
        try:
            agent._transition_to(
                AgentLifecycleState.QUARANTINED,
                {
                    AgentLifecycleState.STARTING,
                    AgentLifecycleState.RUNNING,
                    AgentLifecycleState.STOPPING,
                    AgentLifecycleState.QUARANTINED,
                },
            )
        except RuntimeError as error:
            self.logger.error(
                f"Could not quarantine surviving agent '{agent.name}': {error}"
            )
        return False

    def mark_terminated(self, agent_name: str, key: AttemptKey | None = None) -> None:
        """Record physical exit only for the exact current attempt."""
        agent = self.memory.get_agent(agent_name)
        if agent is not None:
            self._mark_entry_terminated(agent, key)

    @staticmethod
    def _mark_entry_terminated(agent: AgentEntry, key: AttemptKey | None) -> None:
        with agent._state_lock:
            if key is not None and agent.current_attempt_key != key:
                return
            if agent.state not in {
                AgentLifecycleState.TERMINATED,
                AgentLifecycleState.FAILED,
            }:
                agent._transition_to(
                    AgentLifecycleState.TERMINATED,
                    {
                        AgentLifecycleState.STARTING,
                        AgentLifecycleState.RUNNING,
                        AgentLifecycleState.STOPPING,
                        AgentLifecycleState.QUARANTINED,
                    },
                )

    def get_agent(self, agent_name: str) -> AgentEntry:
        agent = self.memory.get_agent(agent_name)
        if not agent:
            raise ValueError(f"Agent '{agent_name}' not found.")
        return agent
