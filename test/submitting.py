"""What the tests of the clients of the command interface share."""

import socket
import time
from typing import Any

from PyOrchestrate import Orchestrator
from PyOrchestrate.core.orchestrator.call_ledger import Caller
from PyOrchestrate.core.orchestrator.service_call import ServiceCall, WaitingReply


def free_address() -> str:
    """Return a local address that nobody uses."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"tcp://127.0.0.1:{probe.getsockname()[1]}"


def invoke(
    orchestrator: Orchestrator,
    service: str,
    capability: str,
    args: dict[str, Any] | None = None,
    *,
    allow_side_effects: bool = False,
    timeout: float | None = None,
    arrived: float | None = None,
    client: str | None = None,
) -> Any:
    """Submit a call without the socket, and return its result or raise its error."""
    start = time.time() if arrived is None else arrived
    reply = WaitingReply()
    orchestrator.capability_broker.submit(
        ServiceCall(
            service,
            capability,
            args or {},
            allow_side_effects,
            reply,
            deadline=None if timeout is None else start + timeout,
            caller=None if client is None else Caller("client", client),
        )
    )
    assert reply.done.wait(20), "the call was never answered"
    if reply.outcome.error is not None:
        raise reply.outcome.error
    return reply.outcome.result
