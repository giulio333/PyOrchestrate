from enum import Enum


class OrchestratorEvent(Enum):
    """
    Enum of events that the orchestrator can emit.
    """

    AGENT_REGISTERED = "agent_registered"
    """Event emitted when an agent is registered. Take the agent name as argument (`agent_name`)."""
    AGENT_READY = "agent_ready"
    """Event emitted when an agent is ready. Take the agent name as argument (`agent_name`)."""
    AGENT_STARTED = "agent_started"
    """Event emitted when an agent is started. Take the agent name as argument (`agent_name`)."""
    AGENT_TERMINATED = "agent_terminated"
    """Event emitted when an agent is terminated. Take the agent name as argument (`agent_name`)."""
    AGENT_ERROR = "agent_error"
    """Event emitted when an agent reports an error. Take the agent name and error message as arguments (`agent_name`, `error_message`)."""
    AGENT_HEARTBEAT = "agent_heartbeat"
    """Event emitted when an agent sends a heartbeat signal. Take the agent name as argument (`agent_name`)."""
