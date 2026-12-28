"""
Client side of the orchestrator command interface.

One function sends a command to a running orchestrator over ZeroMQ and returns
its response payload. The CLI, the web interface and the MCP server all go
through it, so the request and its error handling live in a single place.
"""

from typing import Any, Dict, List, Optional

from PyOrchestrate.core.utilities.messaging import MessageChannel, ServiceMessage

WORKLOAD_COMMANDS = {
    "workloads": "list_workloads",
    "workload-status": "workload_status",
    "scale": "scale_workload",
    "cancel": "cancel_job",
    "run-job": "run_job",
    "reported-state": "reported_state",
}


class OrchestratorUnavailable(Exception):
    """The orchestrator could not be reached.

    Attributes:
        address: The ZeroMQ address the request was sent to.
        timed_out: ``True`` when the request was sent and no response arrived
            within the timeout; ``False`` when the channel could not be opened
            or the request could not be sent at all.
    """

    def __init__(self, message: str, address: str, timed_out: bool):
        super().__init__(message)
        self.address = address
        self.timed_out = timed_out


def request(
    address: str,
    command: str,
    args: Optional[List[Any]] = None,
    *,
    sender: str,
    timeout: float,
) -> Dict[str, Any]:
    """Send one command to the orchestrator and return its response payload.

    The payload is returned as the orchestrator sent it, error responses
    included: ``status`` is ``"success"`` or ``"error"``, with ``code``,
    ``data`` and ``error`` alongside. The request owns its channel and closes
    it before returning, in the calling thread.

    Args:
        address: ZeroMQ address of the orchestrator command interface.
        command: Runtime command name, as accepted by the CLI.
        args: Optional command arguments.
        sender: Identifier of the caller, recorded in the request.
        timeout: Seconds to wait for the response.

    Returns:
        Dict[str, Any]: The response payload.

    Raises:
        ValueError: ``timeout`` is not positive.
        OrchestratorUnavailable: No response within ``timeout``, or the
            channel could not be opened or used.
    """
    if timeout <= 0:
        # A negative value reaches zmq as an infinite poll and never returns.
        raise ValueError(f"timeout must be positive, got {timeout}")
    try:
        channel = MessageChannel("zmq_dealer", address)
    except Exception as e:
        raise OrchestratorUnavailable(
            f"Cannot reach orchestrator at {address}: {e}",
            address=address,
            timed_out=False,
        ) from e

    try:
        msg = ServiceMessage.create_command(
            sender=sender, command=command, args=args or []
        )
        response = channel.send_and_receive(msg, timeout=timeout)
    except Exception as e:
        raise OrchestratorUnavailable(
            f"Cannot reach orchestrator at {address}: {e}",
            address=address,
            timed_out=False,
        ) from e
    finally:
        channel.close()

    if response is None:
        raise OrchestratorUnavailable(
            f"Cannot reach orchestrator at {address}",
            address=address,
            timed_out=True,
        )

    return response.payload
