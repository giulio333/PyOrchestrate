"""Hands what the agents say to the part of the orchestrator that needs it."""

from collections.abc import Callable
import threading
from typing import TYPE_CHECKING, Optional

from PyOrchestrate.core.agent.state_reports import StateReport
from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.messages import (
    AgentClosing,
    AgentReady,
    AgentStarted,
    CapabilityResult,
    Heartbeat,
    Progress,
    ServiceRequest,
)
from PyOrchestrate.core.utilities.event import OrchestratorEvent
from PyOrchestrate.core.utilities.messaging import MessageReceiver

if TYPE_CHECKING:
    from loguru import Logger

    from PyOrchestrate.core.orchestrator.capability_broker import CapabilityBroker
    from PyOrchestrate.core.orchestrator.channel_handler import ChannelHandler
    from PyOrchestrate.core.orchestrator.event_bus import OrchestratorEventBus


class MessageRouter:
    """Route only messages belonging to an agent's active generation.

    What a message is, its class tells; whose it is, the line it came from.
    """

    def __init__(
        self,
        event_bus: "OrchestratorEventBus",
        message_channel: MessageReceiver[tuple[AttemptKey, object]],
        logger: "Logger",
    ):
        # The bus, not the bare EventManager: routed lifecycle events must
        # reach EventStore as well as the registered callbacks.
        self.event_bus = event_bus
        self.message_channel = message_channel
        self.logger = logger
        self._active: dict[AttemptKey, str] = {}
        """The attempts that count, one for each agent, with its name."""
        self._active_lock = threading.Lock()
        self._channel_handler: Optional["ChannelHandler"] = None
        self.capability_broker: Optional["CapabilityBroker"] = None
        """Receives readiness, terminations and capability answers, if set."""

    on_readiness: Callable[[AttemptKey, bool], None] | None = None
    on_progress: Callable[[AttemptKey, int], None] | None = None
    on_state: Callable[[AttemptKey, StateReport], None] | None = None

    def start(self) -> None:
        from PyOrchestrate.core.orchestrator.channel_handler import ChannelHandler

        if self._channel_handler is not None:
            self.logger.warning("MessageRouter already started")
            return
        self._channel_handler = ChannelHandler(
            channel=self.message_channel,
            message_handler=self.route_agent_message,
            name="OrchestratorAgentMessageHandler",
            logger=self.logger,
            poll_timeout=0.05,
            after_poll=self._advance_services,
        )
        self._channel_handler.start()
        self.logger.debug("MessageRouter started")

    def _advance_services(self) -> None:
        if self.capability_broker is not None:
            self.capability_broker.advance_services()

    def stop(self, timeout: float = 2.0) -> None:
        if self._channel_handler is None:
            self.logger.debug("MessageRouter not started, nothing to stop")
            return
        self._channel_handler.stop(timeout=timeout)
        self._channel_handler = None
        self.logger.debug("MessageRouter stopped")

    def is_running(self) -> bool:
        return self._channel_handler is not None

    def activate_generation(self, agent_name: str, key: AttemptKey) -> None:
        """Make one generation authoritative before its instance starts."""
        with self._active_lock:
            for other, name in list(self._active.items()):
                if name == agent_name:
                    del self._active[other]
            self._active[key] = agent_name

    def retire_generation(self, key: AttemptKey) -> bool:
        """Refuse from now on what an attempt says.

        Returns:
            Whether it was the active one of its agent until now.
        """
        with self._active_lock:
            return self._active.pop(key, None) is not None

    def route_agent_message(self, received: tuple[AttemptKey, object]) -> None:
        """Handle a message, unless its attempt is not the active one any more.

        Args:
            received: What ``AgentHub.receive`` returned: the attempt that speaks, and
                its message. One of a class that is not among those of an agent is
                logged and ignored.
        """
        key, message = received
        kind = type(message).__name__
        with self._active_lock:
            agent_name = self._active.get(key)
        if agent_name is None:
            self.logger.debug(f"Ignoring {kind} from an attempt that is over: {key}")
            return
        self.logger.debug(f"Received {kind} from agent '{agent_name}'")
        try:
            self._handle(agent_name, key, message)
        except Exception as error:
            self.logger.error(
                f"Cannot handle a message from agent '{agent_name}': {kind}: "
                f"{type(error).__name__}: {error}"
            )

    def _handle(self, agent_name: str, key: AttemptKey, message: object) -> None:
        broker = self.capability_broker
        match message:
            case CapabilityResult():
                if broker is not None:
                    broker.resolve(key, message)
            case ServiceRequest():
                if broker is not None:
                    broker.route_service(agent_name, key, message)
            case Heartbeat():
                self.event_bus.emit(
                    OrchestratorEvent.AGENT_HEARTBEAT, agent_name=agent_name
                )
            # Progress and state belong to the attempt and are not events: they stay
            # out of the history.
            case Progress():
                if self.on_progress is not None:
                    self.on_progress(key, message.percent)
            case StateReport():
                if self.on_state is not None:
                    self.on_state(key, message)
            case AgentStarted():
                self.event_bus.emit(
                    OrchestratorEvent.AGENT_STARTED, agent_name=agent_name
                )
            case AgentReady():
                if broker is not None and not broker.agent_ready(agent_name, key):
                    return
                if self.on_readiness is not None:
                    self.on_readiness(key, True)
                self.event_bus.emit(
                    OrchestratorEvent.AGENT_READY, agent_name=agent_name
                )
            case AgentClosing():
                if broker is not None:
                    broker.agent_stopping(agent_name, key)
                if self.on_readiness is not None:
                    self.on_readiness(key, False)
            case _:
                self.logger.warning(
                    f"Ignoring a message from agent '{agent_name}': "
                    f"{type(message).__name__} is not a class of "
                    "PyOrchestrate.core.messages"
                )

    def notify_agent_terminated(
        self, agent_name: str, key: AttemptKey, history_data: dict[str, object]
    ) -> None:
        """Publish the physical termination of an attempt exactly once."""
        if not self.retire_generation(key):
            return
        self.event_bus.emit(
            OrchestratorEvent.AGENT_TERMINATED,
            agent_name=agent_name,
            history_data=history_data,
        )
        if self.capability_broker is not None:
            self.capability_broker.agent_terminated(agent_name, key)
