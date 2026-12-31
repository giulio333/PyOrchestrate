"""What the tests of the clients of the command interface share."""

import itertools
import os
import random
import socket
import tempfile
import time
from typing import Any

from PyOrchestrate import Orchestrator
from PyOrchestrate.core.orchestrator.call_ledger import Caller
from PyOrchestrate.core.orchestrator.service_call import ServiceCall, WaitingReply

TEMPORARY = "/tmp" if os.name == "posix" else tempfile.gettempdir()
"""Where the path of a socket of `ipc://` is short enough: that of macOS is too long."""

# With `-n` each worker has a block of these ports for itself, so that one found free
# stays so until its test listens on it. They are below the ports of
# frontend/e2e/ports.ts, from 20,000, and those that the system hands out by itself.
# The more the workers, the smaller the blocks.
_PORTS = range(10_000, 20_000)
_WORKERS = int(os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1"))
_WORKER = int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))
_EACH = len(_PORTS) // _WORKERS
# Modulo, because a worker that takes the place of another has a new number.
_BLOCK = _PORTS[_WORKER % _WORKERS * _EACH :][:_EACH]
# Not from the first one: another run of the tests may be going on.
_turns = itertools.count(random.randrange(_EACH))


def free_port() -> int:
    """Return a local port that nobody uses and that no other worker is given."""
    for turn in itertools.islice(_turns, _EACH):
        port = _BLOCK[turn % _EACH]
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise RuntimeError("no free port")


def socket_address(folder: str, name: str = "command") -> str:
    """An address in a folder, or a free port on Windows, which has no `ipc://`."""
    if os.name == "posix":
        return f"ipc://{folder}/{name}"
    return free_address()


def free_address() -> str:
    """Return a local address on a port from `free_port()`."""
    return f"tcp://127.0.0.1:{free_port()}"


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
