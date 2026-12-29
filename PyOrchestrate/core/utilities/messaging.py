"""The commands that reach an orchestrator from outside, and the channel they take."""

import ipaddress
import json
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from dataclasses import dataclass
from typing import Optional, Literal, Dict, Any
import zmq

from PyOrchestrate.core.utilities.waker import Waker

PROTOCOL_VERSION = "1.0"

# Hosts a `tcp://` endpoint can name that mean "every interface on this
# machine". ZeroMQ accepts `*` as the wildcard; the two addresses are what the
# underlying socket binds for it.
_WILDCARD_HOSTS = frozenset({"*", "", "0.0.0.0", "::"})


def is_local_only(address: str) -> bool:
    """Tell whether a socket bound to `address` stays out of reach of other hosts.

    Used to decide whether binding an endpoint deserves a warning: a `tcp://`
    socket on a wildcard or routable address is reachable from the network,
    while loopback, `ipc://` and `inproc://` are not.

    A host the standard library cannot parse as an address -- a DNS name, or
    ZeroMQ's `tcp://eth0:5555` interface syntax -- counts as reachable: loopback
    cannot be proven from it, and the safe answer is the conservative one.

    Args:
        address (str): ZeroMQ endpoint, e.g. `"tcp://127.0.0.1:5555"`.

    Returns:
        bool: True when nothing outside this machine can reach the socket.

    Examples:
        >>> is_local_only("tcp://127.0.0.1:5555")
        True
        >>> is_local_only("tcp://*:5555")
        False
        >>> is_local_only("ipc:///tmp/orchestrator")
        True
    """
    if not isinstance(address, str):
        return False

    scheme, separator, endpoint = address.partition("://")
    if not separator:
        return False
    if scheme.lower() != "tcp":
        # ipc:// is a filesystem socket and inproc:// never leaves the process;
        # neither is listening on an interface.
        return True

    host = endpoint
    if host.startswith("["):
        # IPv6 literal: `[::1]:5555`. The brackets are what keeps the port
        # separator unambiguous, so they have to go before the rsplit below.
        host, _, _ = host[1:].partition("]")
    else:
        host = host.rsplit(":", 1)[0]

    if host in _WILDCARD_HOSTS:
        return False
    if host.lower() == "localhost":
        return True

    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def now_iso() -> str:
    """Return current timestamp in ISO format."""
    return datetime.now().isoformat()


def generate_request_id() -> str:
    """Generate a unique request ID."""
    return str(uuid.uuid4())


@dataclass
class ServiceMessage:
    sender: str
    type: Literal["COMMAND"]
    payload: Dict[str, Any]  # Always a dict for consistency
    timestamp: datetime

    def to_dict(self) -> Dict[str, object]:
        timestamp = (
            self.timestamp.isoformat()
            if isinstance(self.timestamp, datetime)
            else self.timestamp
        )
        return {
            "sender": self.sender,
            "event_name": self.type,
            "payload": self.payload,
            "timestamp": timestamp,
        }

    def to_json(self, **json_kwargs) -> str:
        """Return a JSON string representation of the event.

        Passes json_kwargs to json.dumps (e.g. indent=2, ensure_ascii=False).
        """
        return json.dumps(
            self.to_dict(),
            **json_kwargs,
        )

    def to_bytes(self) -> bytes:
        """Convert ServiceMessage to bytes for transmission.

        Returns:
            Encoded message bytes with newline terminator
        """
        envelope = {
            "sender": self.sender,
            "event_name": self.type,
            "payload": self.payload,
            "timestamp": (
                self.timestamp.isoformat()
                if isinstance(self.timestamp, datetime)
                else self.timestamp
            ),
        }
        return (json.dumps(envelope, ensure_ascii=False) + "\n").encode()

    @classmethod
    def from_bytes(cls, raw_bytes: bytes) -> "ServiceMessage":
        """Create ServiceMessage from bytes received from transmission.

        Args:
            raw_bytes: Raw message bytes

        Returns:
            ServiceMessage instance

        Raises:
            json.JSONDecodeError: If the bytes cannot be decoded as JSON
            KeyError: If required fields are missing from the envelope
            ValueError: If timestamp cannot be parsed
        """
        envelope = json.loads(raw_bytes.decode().strip())

        # Parse timestamp back to datetime if it's a string
        timestamp = envelope["timestamp"]
        if isinstance(timestamp, str):
            timestamp = datetime.fromisoformat(timestamp)

        return cls(
            sender=envelope["sender"],
            type=envelope["event_name"],
            payload=envelope["payload"],
            timestamp=timestamp,
        )

    @classmethod
    def create_command(
        cls,
        sender: str,
        command: str,
        args: Optional[list] = None,
        request_id: Optional[str] = None,
        meta: Optional[dict] = None,
    ) -> "ServiceMessage":
        """Create a COMMAND type ServiceMessage.

        Args:
            sender: Message sender identifier
            command: Command name
            args: Optional command arguments
            request_id: Optional request identifier
            meta: Optional metadata

        Returns:
            ServiceMessage instance with type="COMMAND"
        """
        return cls(
            sender=sender,
            type="COMMAND",
            payload={
                "command": command,
                "args": args or [],
                "request_id": request_id or generate_request_id(),
                "timestamp": now_iso(),
                "meta": meta or {},
            },
            timestamp=datetime.now(),
        )

    @classmethod
    def create_command_response(
        cls,
        sender: str,
        status: Literal["success", "error"],
        code: int = 0,
        data: Optional[dict] = None,
        request_id: Optional[str] = None,
        error: Optional[str] = None,
        reason: Optional[str] = None,
        error_data: Any = None,
    ) -> "ServiceMessage":
        """Create a COMMAND type ServiceMessage representing a response.

        The payload follows a standard shape used by the CLI command interface:
        - status: "success" or "error"
        - code: numeric status/code (0 for generic success, or HTTP-like error codes)
        - data: dict with response data when status is "success"
        - error: human-readable error string when status is "error"
        - reason: stable code of an expected error of a capability, else None
        - error_data: what that error tells besides its message, else None
        - request_id: correlates this response to the original request
        - protocol_version: the protocol version used by the framework

        Args:
            sender: Message sender identifier (e.g. "orchestrator" or "command_handler").
            status: Command status ("success" or "error").
            code: Numeric response code (default 0).
            data: Optional payload data for successful responses.
            request_id: Optional request identifier to correlate request/response.
            error: Optional error information (string) for error responses.
            reason: The ``reason`` of a ``ServiceError``.
            error_data: The ``data`` of a ``ServiceError``.

        Returns:
            ServiceMessage instance with type="COMMAND" and a standardized payload.
        """
        return cls(
            sender=sender,
            type="COMMAND",
            payload={
                "status": status,
                "error": error,
                "reason": reason,
                "error_data": error_data,
                "code": code,
                "data": data or {},
                "request_id": request_id,
                "timestamp": now_iso(),
                "protocol_version": PROTOCOL_VERSION,
            },
            timestamp=datetime.now(),
        )

    def __str__(self) -> str:
        return f"ServiceMessage(sender={self.sender}, type={self.type})"


_SERVER_LINGER_MS = 500
"""How long closing a server may wait for the answers already sent."""


def _parse_transmission(frames: list[bytes]) -> ServiceMessage:
    """Read the message in the frames of a transmission, its identity left out.

    An empty frame may come first: a ROUTER and a REQ send one, a DEALER does not.

    Args:
        frames: The frames received.

    Returns:
        The message.

    Raises:
        ValueError: The frames hold no message; it tells what is wrong.
    """
    if len(frames) > 1 and frames[0] == b"":
        frames = frames[1:]
    if len(frames) != 1:
        raise ValueError(
            f"The message must be in one frame, not in {len(frames)} frames"
        )
    try:
        envelope = json.loads(frames[0].decode())
    except (ValueError, RecursionError) as error:
        raise ValueError(f"The message is not JSON: {error}") from error
    if not isinstance(envelope, dict):
        raise ValueError("The message must be an object")
    missing = [
        name for name in ("sender", "event_name", "payload") if name not in envelope
    ]
    if missing:
        raise ValueError(f"The message has no {', '.join(missing)}")

    timestamp: Any = envelope.get("timestamp")
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp)
    return ServiceMessage(
        sender=envelope["sender"],
        type=envelope["event_name"],
        payload=envelope["payload"],
        timestamp=timestamp,
    )


class CommandServer:
    """The end of the command channel that an orchestrator holds, a ZeroMQ ROUTER.

    It serves many clients, and tells them apart by an identity: `receive` returns it
    with the message, and `send_to` takes it, so that a client can be answered after
    other requests have arrived. The socket belongs to the thread that receives, which
    is also the one that answers. Any other thread may only call `wake`.
    """

    def __init__(self, address: str) -> None:
        """Start listening.

        Args:
            address: Where the clients connect, such as ``tcp://127.0.0.1:5555``.

        Raises:
            zmq.ZMQError: If the address is not valid, or something else uses it.
        """
        self.address = address
        self.on_malformed: Callable[[bytes, str], None] | None = None
        """What `receive` calls, in its thread, for a transmission that is not a
        message, with the identity of the client and what is wrong.

        If its owner refers to the server too, set it when the server starts being used
        and always `close` that server: the garbage collector hangs on a cycle with an
        open ZeroMQ socket inside.
        """
        self._waker = Waker()
        self._context = zmq.Context()
        self._socket = self._context.socket(zmq.ROUTER)
        self._socket.setsockopt(zmq.LINGER, _SERVER_LINGER_MS)
        self._poller = zmq.Poller()
        self._poller.register(self._socket, zmq.POLLIN)
        self._poller.register(self._waker.reader, zmq.POLLIN)
        try:
            self._socket.bind(address)
        except Exception:
            self.close()
            raise

    def receive(self, timeout: float) -> tuple[bytes, ServiceMessage] | None:
        """Return the next message, with the identity of the client that sent it.

        Args:
            timeout: Seconds to wait at most.

        Returns:
            None if nothing came in time, if `wake` was called, or if what came was not
            a message, which `on_malformed` is told.

        Raises:
            ValueError: If the server is closed.
        """
        if self._socket.closed:
            raise ValueError("The command server is closed")
        ready = dict(self._poller.poll(int(timeout * 1000)))
        self._waker.clear()
        if self._socket not in ready:
            return None
        identity, *frames = self._socket.recv_multipart(zmq.NOBLOCK)
        try:
            return identity, _parse_transmission(frames)
        except ValueError as error:
            if self.on_malformed is not None:
                self.on_malformed(identity, str(error))
            return None

    def send_to(self, identity: bytes, msg: ServiceMessage) -> None:
        """Send a message to one client.

        ZeroMQ drops it if that client is gone. Nothing happens on a closed server.

        Args:
            identity: The client, as `receive` returned it.
            msg: The message.
        """
        if not self._socket.closed:
            self._socket.send_multipart([identity, b"", msg.to_json().encode()])

    def wake(self) -> None:
        """Make `receive` return at once. The one method for any thread.

        It lets a thread that has prepared an answer hand it to the one that owns the
        socket, without waiting for its timeout. A wake-up that finds no `receive` in
        progress ends the next one, and several before it count as one. Nothing happens
        on a closed server.
        """
        self._waker.set()

    def close(self) -> None:
        """Stop listening, once the answers already sent have left.

        It waits half a second at most for the clients that do not read theirs. Calling
        this more than once is safe.
        """
        self._socket.close()
        self._waker.close()
        self._context.term()


class CommandClient:
    """The end of the command channel that a client holds, a ZeroMQ DEALER.

    It makes one request at a time, in the thread that has created it.
    """

    def __init__(self, address: str) -> None:
        """Connect to an orchestrator, which does not have to be there yet.

        Args:
            address: Where the orchestrator listens, such as ``tcp://127.0.0.1:5555``.

        Raises:
            zmq.ZMQError: If the address is not valid.
        """
        self._context = zmq.Context()
        self._socket = self._context.socket(zmq.DEALER)
        self._socket.setsockopt(zmq.LINGER, 0)
        try:
            self._socket.connect(address)
        except Exception:
            self.close()
            raise

    def send_and_receive(
        self, msg: ServiceMessage, timeout: float
    ) -> ServiceMessage | None:
        """Send a request and wait for its answer.

        The late answer to an earlier request, which has the ``request_id`` of that one,
        is dropped.

        Args:
            msg: The request, made with ``ServiceMessage.create_command``.
            timeout: Seconds to wait at most.

        Returns:
            The answer, or None if none came in time or it cannot be read.
        """
        deadline = time.monotonic() + timeout
        self._socket.send_string(msg.to_json())
        while self._socket.poll(max(0, int((deadline - time.monotonic()) * 1000))):
            try:
                answer = _parse_transmission(self._socket.recv_multipart(zmq.NOBLOCK))
            except ValueError:
                return None
            # The answer to a message the server could not read names no request.
            if answer.payload.get("request_id") in (msg.payload["request_id"], None):
                return answer
        return None

    def close(self) -> None:
        """Close the connection. Calling this more than once is safe."""
        self._socket.close()
        self._context.term()
