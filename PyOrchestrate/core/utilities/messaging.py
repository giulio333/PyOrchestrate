import ipaddress
import queue
import multiprocessing
import json
import socket
import threading
import uuid
from datetime import datetime
from dataclasses import dataclass
from typing import Callable, Optional, Literal, Dict, Any, Protocol
import zmq

# Constants
DEFAULT_ZMQ_ADDRESS = "tcp://127.0.0.1:5555"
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
    type: Literal["COMMAND", "STATUS"]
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

    @classmethod
    def create_status(
        cls,
        sender: str,
        status: str,
        event_name: Optional[str] = None,
        error: Optional[str] = None,
        generation_id: Optional[int] = None,
    ) -> "ServiceMessage":
        """Create a STATUS type ServiceMessage.

        Args:
            sender: Message sender identifier
            status: Status message content
            data: Optional additional data to include in the status message

        Returns:
            ServiceMessage instance with type="STATUS"
        """
        payload: Dict[str, Any] = {
            "status": status,
            "error": error or "",
            "event": event_name or "",
        }
        if generation_id:
            payload["generation_id"] = generation_id
        return cls(
            sender=sender,
            type="STATUS",
            payload=payload,
            timestamp=datetime.now(),
        )

    def __str__(self) -> str:
        return f"ServiceMessage(sender={self.sender}, type={self.type})"


class MessageSender(Protocol):
    """What an agent needs to send its messages."""

    @property
    def closed(self) -> bool: ...

    def send(self, target: str, msg: ServiceMessage) -> None: ...


# How long closing a ROUTER may wait for the messages already sent.
_ROUTER_LINGER_MS = 500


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


class _Waker:
    """Interrupts a ZeroMQ poll from another thread.

    A ZeroMQ socket belongs to one thread, so the poll also watches a plain socket
    that any thread may write to.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending = False
        # Not a pipe: on Windows only sockets can be polled.
        self._reader, self._writer = socket.socketpair()

    @property
    def reader(self) -> socket.socket:
        """The socket to poll: it is readable from `set` to `clear`."""
        return self._reader

    def set(self) -> None:
        """Make the poll return; does nothing once closed."""
        with self._lock:
            if self._pending or self._writer.fileno() == -1:
                return
            self._writer.send(b"\0")
            self._pending = True

    def clear(self) -> None:
        """Forget the wake-ups so far."""
        with self._lock:
            if self._pending:
                self._reader.recv(1)
                self._pending = False

    def close(self) -> None:
        with self._lock:
            self._pending = False
            self._reader.close()
            self._writer.close()


class MessageReceiver(Protocol):
    """What a ``ChannelHandler`` reads its messages from."""

    def receive(self, timeout: Optional[float]) -> Optional[ServiceMessage]: ...


class MessageChannel:
    """A message channel for communication between agents and orchestrators.

    Provides a unified interface for sending and receiving messages across different
    communication protocols including thread queues, process queues, and ZeroMQ sockets.
    The channel automatically handles the underlying communication mechanism based on the
    specified type, allowing seamless communication between system components.

    Attributes:
        a_type: The type of communication channel ('thread', 'process', 'zmq_router', or 'zmq_dealer').
        zmq_address: ZeroMQ address (only used for ZMQ types, e.g., 'tcp://127.0.0.1:5555').
        on_malformed: For a ROUTER only, `None` at first. `receive` calls it, in its thread,
            for a transmission that is not a message, with the identity of the client and
            what is wrong, so that the owner can answer with `send_to`. `receive` returns
            `None` in any case.

    Example:
        >>> # Server mode (orchestrator)
        >>> server = MessageChannel('zmq_router', 'tcp://127.0.0.1:5555')
        >>> msg = ServiceMessage('agent1', 'STATUS', 'running', datetime.now())
        >>> server.send('target', msg)
        >>> received = server.receive(timeout=1.0)

        >>> # Client mode (CLI/web service)
        >>> client = MessageChannel('zmq_dealer', 'tcp://127.0.0.1:5555')
        >>> response = client.send_and_receive(msg, timeout=5.0)
        >>> client.close()
    """

    def __init__(
        self,
        a_type: Literal["thread", "process", "zmq_router", "zmq_dealer"],
        zmq_address: str = DEFAULT_ZMQ_ADDRESS,
    ):
        self.a_type = a_type
        self.zmq_address = zmq_address
        self.on_malformed: Optional[Callable[[bytes, str], None]] = None
        self._zmq_context: Optional[zmq.Context] = None
        self._zmq_socket: Optional[zmq.Socket] = None
        self._closed = False
        # Identity of the client a ROUTER channel last received from.
        self._last_identity: Optional[bytes] = None
        self._waker: Optional[_Waker] = None  # For a ROUTER only.
        # Declared once for the two queue flavours -- a `queue.Queue` for a
        # thread, a `multiprocessing.Queue` for a process. The two ZeroMQ
        # flavours never assign it: they talk through `_zmq_socket`.
        self._queue: queue.Queue | multiprocessing.queues.Queue

        if a_type == "thread":
            self._queue = queue.Queue()
        elif a_type == "process":
            self._queue = multiprocessing.Queue()
        elif a_type == "zmq_router":
            self._setup_zmq_router()
        elif a_type == "zmq_dealer":
            self._setup_zmq_dealer()
        else:
            raise ValueError(
                "Invalid a_type. Must be 'thread', 'process', 'zmq_router', or 'zmq_dealer'."
            )

    @property
    def closed(self) -> bool:
        """Whether the process queue has been closed."""
        return self._closed

    @property
    def last_identity(self) -> Optional[bytes]:
        """Identity of the client the last message was received from.

        Only a ROUTER channel tracks it: read it right after ``receive`` to
        answer that client later with :meth:`send_to`. ``None`` for every other
        channel type, and for a ROUTER that has received nothing yet.
        """
        if self.a_type != "zmq_router":
            return None
        return self._last_identity

    def send_to(self, identity: bytes, msg: ServiceMessage) -> None:
        """Send a message to one client of a ROUTER channel.

        Unlike :meth:`send`, which answers the client received from last, the
        recipient is named, so a reply can be sent after other requests were
        received in between. A client that is no longer connected is dropped
        silently by ZeroMQ. Like every use of the socket, call it from the
        thread that receives on the channel.

        Args:
            identity: Client identity, as returned by :attr:`last_identity`.
            msg: The ServiceMessage to send.

        Raises:
            ValueError: The channel is not a ROUTER.
        """
        if self.a_type != "zmq_router":
            raise ValueError("send_to is only available for zmq_router mode")
        if not self._zmq_socket:
            return
        try:
            self._zmq_socket.send_multipart([identity, b"", msg.to_json().encode()])
        except zmq.Again:
            # Would block, skip this message, as send() does.
            pass

    def wake(self) -> None:
        """Make :meth:`receive` of a ROUTER channel return at once.

        The one method to call from any thread: it lets a thread that prepared
        something for the socket hand it to the thread that owns the socket, without
        waiting for its timeout. A wake-up that finds no ``receive`` in progress ends
        the next one, and several before it count as one. Nothing happens on a closed
        channel.

        Raises:
            ValueError: The channel is not a ROUTER.
        """
        if self.a_type != "zmq_router":
            raise ValueError("wake is only available for zmq_router mode")
        if self._waker:
            self._waker.set()

    def send(self, target: str, msg: ServiceMessage) -> None:
        """Send a message through the communication channel.

        Sends a ServiceMessage through the appropriate communication mechanism based on
        the channel type. For thread/process queues, the message is queued directly.
        For ZMQ sockets, the message is sent as JSON frames.

        Args:
            target: The intended recipient identifier. For ZMQ ROUTER, this is used
                   for routing. For queues, it's ignored.
            msg: The ServiceMessage instance to send containing sender, type, payload,
                and timestamp information.
        """
        if self.a_type in ["thread", "process"]:
            self._queue.put(msg)
        elif self.a_type in ["zmq_router", "zmq_dealer"]:
            self._send_zmq(target, msg)

    def receive(self, timeout: Optional[float]) -> Optional[ServiceMessage]:
        """Receive a message from the communication channel.

        Args:
            timeout: Maximum time in seconds to wait for a message. If None, the
                     call may block indefinitely for queue-based channels or use the
                     default blocking behaviour for ZMQ sockets.

        Returns:
            A ServiceMessage if one was received, None if no message is available,
            timeout was reached or :meth:`wake` was called.
        """
        if self.a_type in ["thread", "process"]:
            try:
                msg = self._queue.get(timeout=timeout)
                return msg
            except queue.Empty:
                return None
        elif self.a_type in ["zmq_router", "zmq_dealer"]:
            return self._receive_zmq(timeout)
        return None

    def send_and_receive(
        self, msg: ServiceMessage, timeout: float = 5.0, auto_close: bool = False
    ) -> Optional[ServiceMessage]:
        """Send a message and wait for response (dealer mode only).

        Args:
            msg: ServiceMessage to send.
            timeout: Maximum time to wait for response in seconds.
            auto_close: Whether to close the connection after receiving response.

        Returns:
            ServiceMessage response if successful, None otherwise.
        """
        if self.a_type != "zmq_dealer":
            raise ValueError("send_and_receive is only available for zmq_dealer mode")

        self.send("", msg)  # Empty target for dealer
        response = self.receive(timeout)

        if auto_close:
            self.close()

        return response

    def close(self):
        """Close the message channel and cleanup resources.

        For ZMQ channels, closes the socket and terminates the context. For a
        process channel, closes the `multiprocessing.Queue` and joins its feeder
        thread: leaving it open kept a thread and a pipe alive for the life of
        the process. A thread channel holds a plain `queue.Queue`, which owns
        nothing to release.

        Calling this more than once is safe.
        """
        if self.a_type in ["zmq_router", "zmq_dealer"]:
            if self._zmq_socket:
                self._zmq_socket.close()
                self._zmq_socket = None
            if self._waker:
                self._waker.close()
            if self._zmq_context:
                self._zmq_context.term()
                self._zmq_context = None
        elif self.a_type == "process" and not self._closed:
            self._closed = True
            # Only a process channel holds a `multiprocessing.Queue`.
            assert isinstance(self._queue, multiprocessing.queues.Queue)
            self._queue.close()
            # The queue object is kept: sending or receiving on it now raises
            # ValueError, which ChannelHandler already reads as "this channel is
            # gone".
            self._queue.join_thread()

    def discard(self) -> None:
        """Close the channel without waiting for what this process queued.

        For a process channel this process wrote to -- the orchestrator side of
        a capability request queue -- `close()` would join the feeder thread,
        which blocks while the reader is gone and the pipe still holds unread
        messages. Here the feeder is cancelled first, so the call returns at
        once and the unread messages are dropped. Other channel types are
        closed as `close()` does.

        Calling this more than once is safe.
        """
        if self.a_type != "process":
            self.close()
            return
        if self._closed:
            return
        self._closed = True
        assert isinstance(self._queue, multiprocessing.queues.Queue)
        self._queue.cancel_join_thread()
        self._queue.close()

    def _setup_zmq_router(self):
        """Setup ZMQ ROUTER socket (server mode for orchestrator)."""
        self._zmq_context = zmq.Context()
        self._zmq_socket = self._zmq_context.socket(zmq.ROUTER)
        assert self._zmq_socket is not None
        # The last answers leave before the socket does, if their clients read them.
        self._zmq_socket.setsockopt(zmq.LINGER, _ROUTER_LINGER_MS)
        self._zmq_socket.bind(self.zmq_address)
        self._waker = _Waker()

    def _setup_zmq_dealer(self):
        """Setup ZMQ DEALER socket (client mode for CLI/web)."""
        self._zmq_context = zmq.Context()
        self._zmq_socket = self._zmq_context.socket(zmq.DEALER)
        assert self._zmq_socket is not None
        self._zmq_socket.setsockopt(zmq.LINGER, 0)
        self._zmq_socket.connect(self.zmq_address)

    def _send_zmq(self, target: str, msg: ServiceMessage) -> None:
        """Send message via ZMQ socket.

        For ROUTER: sends with client identity (must be set by _receive_zmq).
        For DEALER: sends without identity frame.
        """
        if not self._zmq_socket:
            return

        msg_json = msg.to_json()

        try:
            if self.a_type == "zmq_router":
                # ROUTER: Reply to last client (identity set by _receive_zmq)
                if not self._last_identity:
                    raise RuntimeError(
                        "ROUTER: no client identity for reply. Must receive before send."
                    )

                self._zmq_socket.send_multipart(
                    [self._last_identity, b"", msg_json.encode()]
                )
            else:  # zmq_dealer
                self._zmq_socket.send_string(msg_json)
        except zmq.Again:
            # Would block, skip this message
            pass

    def _receive_zmq(self, timeout: Optional[float]) -> Optional[ServiceMessage]:
        """Receive message via ZMQ socket.

        For ROUTER: receives with client identity as first frame, stores it.
        For DEALER: receives without identity frame.

        Returns the ServiceMessage or None if timeout.
        """
        zmq_socket = self._zmq_socket
        if not zmq_socket:
            return None

        try:
            if not self._wait_zmq(zmq_socket, timeout):
                return None
            frames = zmq_socket.recv_multipart(zmq.NOBLOCK)
        except zmq.Again:
            return None

        if self.a_type == "zmq_router":
            self._last_identity = frames.pop(0)  # Store for reply
        try:
            return _parse_transmission(frames)
        except ValueError as error:
            if self._last_identity is not None and self.on_malformed:
                self.on_malformed(self._last_identity, str(error))
            return None

    def _wait_zmq(self, zmq_socket: zmq.Socket, timeout: Optional[float]) -> bool:
        """Wait for a transmission or a wake-up; tell whether a transmission is there."""
        timeout_ms = int(timeout * 1000) if timeout is not None else -1
        if self._waker is None:
            return bool(zmq_socket.poll(timeout_ms, zmq.POLLIN))

        poller = zmq.Poller()
        poller.register(zmq_socket, zmq.POLLIN)
        poller.register(self._waker.reader, zmq.POLLIN)
        ready = dict(poller.poll(timeout_ms))
        self._waker.clear()
        return zmq_socket in ready
