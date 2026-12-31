import math
import time
import warnings

import zmq
from abc import abstractmethod
from collections.abc import Callable
from enum import IntEnum
from typing import Any, TypeVar, overload
from PyOrchestrate.core.plugins.plugin_protocols import PluginProtocol

# How long finalize() lets undelivered messages leave the queue. ZeroMQ's own
# default is to wait forever.
_FINALIZE_LINGER_MS = 1000

_Read = TypeVar("_Read")


def _caller_context_error(plugin: PluginProtocol) -> ValueError:
    return ValueError(
        f"{type(plugin).__name__} cannot be copied with a context= of yours, "
        "because a context belongs to its process. Leave context= out."
    )


class SocketType(IntEnum):
    """
    Enum for ZeroMQ socket types.

    Attributes:
        PUB (int): Publish socket type.
        SUB (int): Subscribe socket type.
        REQ (int): Request socket type.
        REP (int): Reply socket type.
        PUSH (int): Push socket type.
        PULL (int): Pull socket type.
        ROUTER (int): Router socket type.
        DEALER (int): Dealer socket type.
        PAIR (int): Pair socket type.
    """

    PUB = zmq.PUB
    SUB = zmq.SUB
    REQ = zmq.REQ
    REP = zmq.REP
    PUSH = zmq.PUSH
    PULL = zmq.PULL
    ROUTER = zmq.ROUTER
    DEALER = zmq.DEALER
    PAIR = zmq.PAIR


class ZeroMQSocketPlugin(PluginProtocol):
    """
    Shared behaviour of the plugins that own a single ZeroMQ socket.

    Every ZeroMQ plugin in this module holds one socket, hands it out only once
    `initialize()` has run, sends and receives whole messages with an optional
    non-blocking flag, or time limit when receiving, and closes both socket and
    context on `finalize()`. Only `initialize()` genuinely differs between them —
    which socket type to create, whether to bind or connect, which options to set
    — so that is the one method subclasses must implement.

    Subclass it to support a socket type this module does not cover:

    ```python
    from PyOrchestrate.core.plugins.com import SocketType, ZeroMQSocketPlugin


    class ZeroMQXPubXSub(ZeroMQSocketPlugin):

        def initialize(self):
            if self._initialized:
                return
            self._socket = self.context.socket(zmq.XPUB)
            self._socket.bind(self.address)
            self._initialized = True
    ```

    Attributes:
        address (str): The address the socket binds or connects to.
        context (zmq.Context): The ZeroMQ context. The plugin's own one is
            created the first time it is used.
        hwm (int | None): The high water mark applied by `initialize()`, when
            the subclass supports one.
        socket (zmq.Socket): The ZeroMQ socket. Raises until `initialize()` runs.
        required (bool): Whether an agent fails to start when `initialize()` does.
        available (bool): Whether the socket is open.
    """

    def __init__(
        self,
        address: str,
        context: zmq.Context | None = None,
        hwm: int | None = None,
        *,
        required: bool | None = None,
    ):
        """
        Stores the connection parameters without touching the network.

        Nothing is opened here: no context and no socket exist until the plugin
        is used, so `apply()` can copy it and send it to another process.

        A context passed in belongs to the caller: `finalize()` closes the
        socket but leaves that context running, so several plugins you
        initialize yourself can share one. A plugin holding it cannot go in the
        `Plugin` of an agent given to `apply()`. Close the sockets you create
        from a plugin's context, or terminating it waits forever.

        Args:
            address (str): The address to bind/connect the socket.
            context (zmq.Context, optional): A context of yours, for a plugin you
                initialize yourself. Defaults to None: the plugin creates its own.
            hwm (int, optional): The high water mark for the socket. Defaults to None.
            required (bool, optional): Whether the agent fails to start when
                `initialize()` does. Defaults to None, which leaves the class
                attribute in charge: False unless a subclass says otherwise.
        """
        self.address = address
        self._context = context
        self.hwm = hwm
        if required is not None:
            self.required = required

        self._owns_context = context is None
        self._socket: zmq.Socket | None = None
        self._initialized = False

    @property
    def context(self) -> zmq.Context:
        """The context of the socket: the one passed in, or the plugin's own.

        An own context is created the first time it is used.
        """
        if self._context is None:
            self._context = zmq.Context()
        return self._context

    @context.setter
    def context(self, value: zmq.Context) -> None:
        self._context = value

    def __getstate__(self) -> dict[str, Any]:
        """Leave the context behind: `apply()` copies a plugin and may pickle it.

        Raises:
            ValueError: If the plugin holds a socket or a context of the
                caller's, which cannot be copied.
        """
        if not self._owns_context:
            raise _caller_context_error(self)
        if self._socket is not None:
            raise ValueError(
                f"{type(self).__name__} is already initialized: give apply() a "
                "plugin you did not initialize"
            )
        return {**vars(self), "_context": None}

    @property
    def socket(self) -> zmq.Socket:
        if not self._socket:
            raise RuntimeError(
                "Socket not initialized. Did you forget to call initialize?"
            )
        return self._socket

    @property
    def available(self) -> bool:
        """Whether the socket is open: `initialize()` succeeded and nothing closed it.

        It does not say whether a peer is there to answer.
        """
        if "_available" in vars(self):
            return self._available
        socket = self._socket
        return self._initialized and socket is not None and not socket.closed

    @available.setter
    def available(self, value: bool) -> None:
        # A subclass written before the property may keep a flag of its own here.
        self._available = value

    def setsockopt(self, option, value) -> None:
        """
        Sets a socket option on the underlying socket.

        Args:
            option: The ZeroMQ socket option (e.g. `zmq.SUBSCRIBE`).
            value: The value to set.

        Raises:
            RuntimeError: If `initialize()` has not run.
        """
        self.socket.setsockopt(option, value)

    @abstractmethod
    def initialize(self):
        """
        Creates the socket and binds or connects it.

        Implementations must return early when `self._initialized` is already
        true, and set it once the socket is ready.
        """

    def send(self, message: bytes, blocking: bool = True) -> None:
        """
        Sends a message using ZeroMQ.

        Args:
            message (bytes): The message to be sent.
            blocking (bool, optional): If True, the operation blocks until
                complete. If False, returns immediately and may raise
                zmq.error.Again if the message cannot be queued. Defaults to True.

        Raises:
            zmq.error.Again: If the message cannot be queued and blocking is False.
        """
        if blocking:
            self.socket.send(message)
        else:
            self.socket.send(message, zmq.NOBLOCK)

    @overload
    def recv(self, blocking: bool = True, *, timeout: None = None) -> bytes: ...

    @overload
    def recv(self, blocking: bool = True, *, timeout: float) -> bytes | None: ...

    def recv(
        self, blocking: bool = True, *, timeout: float | None = None
    ) -> bytes | None:
        """
        Receives a message using ZeroMQ.

        Without arguments it waits until a message arrives, and nothing interrupts
        it: an agent that waits here does not notice that it is asked to stop. With
        `timeout` it gives up after that time.

        On a REQ socket a wait that ends without the reply leaves the socket unable
        to send: ZeroMQ still expects that reply. Receive again, because it may be
        late, or set `zmq.REQ_RELAXED` and `zmq.REQ_CORRELATE` before the first
        request to be able to send another one.

        Args:
            blocking (bool, optional): If False, returns immediately and raises
                zmq.error.Again if no message is available. Defaults to True.
            timeout (float, optional): The most seconds to wait. 0 does not wait.
                `ZeroMQPoller.poll()` takes milliseconds instead. Defaults to None,
                which leaves `blocking` in charge.

        Returns:
            bytes | None: The received message, which may be empty, or None if
                nothing arrived within `timeout`.

        Raises:
            ValueError: If `timeout` is negative or not finite, or given together
                with `blocking=False`.
            zmq.error.Again: If no message is available and blocking is False.
            zmq.error.ZMQError: If the socket may not receive now, such as a REQ
                socket that has not sent a request.
        """
        return self._recv_waiting(self._recv_with_flags, blocking, timeout)

    def _recv_with_flags(self, flags: int) -> bytes:
        """Read one message from the socket: what `recv()` returns."""
        return self.socket.recv(flags)

    def _recv_waiting(
        self, read: Callable[[int], _Read], blocking: bool, timeout: float | None
    ) -> _Read | None:
        """Call `read` with the flags of ZeroMQ, waiting as `recv()` was asked to."""
        if timeout is None:
            return read(0 if blocking else zmq.NOBLOCK)
        if not blocking:
            raise ValueError(
                "timeout does not go with blocking=False: timeout=0 does not wait"
            )
        if not 0 <= timeout < math.inf:
            raise ValueError(f"timeout must be 0 or more seconds, not {timeout}")
        deadline = time.monotonic() + timeout
        while True:
            # Read first: a poll does not tell a socket that may not receive now
            # from one that has no message.
            try:
                return read(zmq.NOBLOCK)
            except zmq.Again:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self.socket.poll(math.ceil(left * 1000))

    def finalize(self):
        """
        Finalizes the ZeroMQ plugin.

        Closes the socket, and terminates the context only when the plugin
        created it. A context received from the caller is left alone:
        `zmq.Context.term()` blocks until every socket in the context is
        closed, so terminating a shared one hung the first plugin to finalize
        on the sockets its siblings still held, and poisoned the context for
        them in the meantime.

        Messages still queued get one second to reach the peer, then they are
        dropped. ZeroMQ would otherwise wait for them forever, and an agent
        whose peer is gone could never stop. Set `zmq.LINGER` with
        `setsockopt()` to allow a different number of milliseconds; its default
        of -1, no limit, is the value replaced here.

        Also cleans up after an `initialize()` that failed halfway. Does
        nothing when there is nothing to close.
        """
        self._close()

    def _close(self) -> None:
        started = self._initialized
        try:
            if self._socket is not None:
                self._limit_linger()
                self._socket.close()
                self._socket = None
        finally:
            self._initialized = False
            if self._owns_context and self._context is not None:
                self._release_own_context(started)

    def _release_own_context(self, started: bool) -> None:
        """Terminates the plugin's context, without waiting on a failed start."""
        context = self.context
        if context.closed:
            return
        if started:
            context.term()
            return
        # initialize() did not finish: a socket it did not keep may still be
        # open, and term() would wait for it forever.
        context.destroy(linger=_FINALIZE_LINGER_MS)
        self._context = None  # A later initialize() gets a new one.

    def _limit_linger(self) -> None:
        """Replaces an unlimited linger, unless the socket is already going away."""
        if self.socket.closed:
            return
        try:
            if self.socket.getsockopt(zmq.LINGER) == -1:
                self.socket.setsockopt(zmq.LINGER, _FINALIZE_LINGER_MS)
        except zmq.ContextTerminated:
            # The owner is terminating the shared context: only close() is left.
            pass


class ZeroMQPubSub(ZeroMQSocketPlugin):
    """
    ZeroMQ Pub/Sub communication plugin.

    This plugin provides communication using ZeroMQ Pub/Sub sockets.

    Messages travel as two frames, topic then payload: `send()` prepends the
    topic and `recv()` drops it, returning the payload alone.

    Example:
        >>> from PyOrchestrate.plugins import SocketType, ZeroMQPubSub
        >>> zmq_plugin = ZeroMQPubSub("tcp://localhost:5555", SocketType.PUB)
        >>> zmq_plugin.initialize()
        >>> zmq_plugin.send(b"Hello, World!")

    Attributes:
        context (zmq.Context): The ZeroMQ context.
        socket (zmq.Socket): The ZeroMQ socket.

    """

    def __init__(
        self,
        address: str,
        socket_type: int,
        subscribe_topic: bytes = b"",
        context: zmq.Context | None = None,
        *,
        required: bool | None = None,
    ):
        """
        Initializes the ZeroMQPlugin.

        Args:
            address (str): The address to bind/connect the socket.
            socket_type (int): The type of ZeroMQ socket
                (e.g., SocketType.PUB, SocketType.SUB).
            subscribe_topic (bytes): The topic to subscribe to
                (only for SocketType.SUB). Defaults to b"" (all topics).
            context (zmq.Context, optional): The ZeroMQ context.
                Defaults to None.
            required (bool, optional): Whether the agent fails to start when
                `initialize()` does. Defaults to None, which leaves the class
                attribute in charge: False unless a subclass says otherwise.
        """
        super().__init__(address, context, required=required)
        self.socket_type = socket_type
        self.subscribe_topic = subscribe_topic

    def initialize(self):
        """
        Initializes the ZeroMQ plugin.

        For SocketType.PUB, binds to the address.
        For SocketType.SUB, connects to the address and subscribes to the topic.
        """
        if self._initialized:
            return

        if self.socket_type == SocketType.PUB:
            self._socket = self.context.socket(SocketType.PUB)
            self._socket.bind(self.address)
        elif self.socket_type == SocketType.SUB:
            self._socket = self.context.socket(SocketType.SUB)
            self._socket.connect(self.address)

            self._socket.setsockopt(zmq.SUBSCRIBE, self.subscribe_topic)

        else:
            raise ValueError("Unsupported socket type for ZeroMQPubSub plugin.")

        self._initialized = True

    def _recv_with_flags(self, flags: int) -> bytes:
        _topic, message = self.socket.recv_multipart(flags)
        return message

    def send(
        self, message: bytes, blocking: bool = True, *, topic: bytes = b""
    ) -> None:
        """
        Sends a message using ZeroMQ, prefixed by its topic frame.

        `blocking` comes second, as on every other plugin, so that a call
        written against `ZeroMQSocketPlugin.send()` keeps its meaning here;
        `topic` is keyword-only.

        Deprecated:
            Passing the topic as the second positional argument -- the
            parameter order this method had in 0.3.0 and earlier -- still
            works and raises a `DeprecationWarning`. Pass it by keyword
            instead: `send(message, topic=b"topic")`.

        Args:
            message (bytes): The message to be sent.
            blocking (bool, optional): If True, the operation blocks until
                complete. If False, returns immediately and may raise
                zmq.error.Again if the message cannot be queued. Defaults to True.
            topic (bytes, optional): The topic to use for the message. Defaults to b"".

        Raises:
            zmq.error.Again: If the message cannot be queued and blocking is False.
        """
        if isinstance(blocking, bytes):
            warnings.warn(
                "Passing the topic as the second positional argument of "
                "ZeroMQPubSub.send() is deprecated and will stop working in a "
                "future release; pass it by keyword: send(message, "
                'topic=b"topic").',
                DeprecationWarning,
                stacklevel=2,
            )
            topic, blocking = blocking, True

        if blocking:
            self.socket.send_multipart([topic, message])
        else:
            self.socket.send_multipart([topic, message], zmq.NOBLOCK)


class ZeroMQReqRep(ZeroMQSocketPlugin):
    """
    ZeroMQ REQ/REP communication plugin.

    This plugin provides communication using ZeroMQ REQ/REP sockets.

    Example:
        >>> from PyOrchestrate.plugins import SocketType, ZeroMQReqRep
        >>> reqrep = ZeroMQReqRep("tcp://localhost:5555", SocketType.REQ)
        >>> reqrep.initialize()
        >>> reqrep.send(b"Hello")
        >>> reply = reqrep.recv()

    Attributes:
        context (zmq.Context): The ZeroMQ context.
        socket (zmq.Socket): The ZeroMQ socket.

    """

    def __init__(
        self,
        address: str,
        socket_type: int,
        context: zmq.Context | None = None,
        *,
        required: bool | None = None,
    ):
        """
        Initializes the ZeroMQ REQ/REP plugin.

        Args:
            address (str): The address to bind/connect the socket.
            socket_type (int): The type of ZeroMQ socket (e.g., SocketType.REQ, SocketType.REP).
            context (zmq.Context, optional): The ZeroMQ context. Defaults to None.
            required (bool, optional): Whether the agent fails to start when
                `initialize()` does. Defaults to None, which leaves the class
                attribute in charge: False unless a subclass says otherwise.
        """
        super().__init__(address, context, required=required)
        self.socket_type = socket_type

    def initialize(self):
        """
        Initializes the ZeroMQ plugin.

        For zmq.REQ, connects to the address.
        For zmq.REP, binds to the address.
        """
        if self._initialized:
            return

        if self.socket_type == SocketType.REQ:
            self._socket = self.context.socket(SocketType.REQ)
            self._socket.connect(self.address)
        elif self.socket_type == SocketType.REP:
            self._socket = self.context.socket(SocketType.REP)
            self._socket.bind(self.address)
        else:
            raise ValueError("Unsupported socket type for ZeroMQReqRep plugin.")

        self._initialized = True


class ZeroMQPushPull(ZeroMQSocketPlugin):
    """
    ZeroMQ PUSH/PULL communication plugin.

    This plugin provides communication using ZeroMQ PUSH/PULL sockets for
    distributed pipeline processing.

    The socket is one-directional: `send()` rejects a PULL socket and `recv()`
    rejects a PUSH one.

    Example:
        >>> # Producer (PUSH)
        >>> from PyOrchestrate.plugins import SocketType, ZeroMQPushPull
        >>> push = ZeroMQPushPull("tcp://localhost:5555", SocketType.PUSH)
        >>> push.initialize()
        >>> push.send(b"Task data")
        >>>
        >>> # Worker (PULL)
        >>> pull = ZeroMQPushPull("tcp://localhost:5555", SocketType.PULL)
        >>> pull.initialize()
        >>> task = pull.recv()

    Attributes:
        context (zmq.Context): The ZeroMQ context.
        socket (zmq.Socket): The ZeroMQ socket.

    """

    def __init__(
        self,
        address: str,
        socket_type: int,
        context: zmq.Context | None = None,
        hwm: int | None = None,
        *,
        required: bool | None = None,
    ):
        """
        Initializes the ZeroMQ PUSH/PULL plugin.

        Args:
            address (str): The address to bind/connect the socket.
            socket_type (int): The type of ZeroMQ socket (SocketType.PUSH or SocketType.PULL).
            context (zmq.Context, optional): The ZeroMQ context. Defaults to None.
            hwm (int, optional): The high water mark for the socket. Defaults to None.
            required (bool, optional): Whether the agent fails to start when
                `initialize()` does. Defaults to None, which leaves the class
                attribute in charge: False unless a subclass says otherwise.
        """
        super().__init__(address, context, hwm, required=required)
        self.socket_type = socket_type

    def initialize(self):
        """
        Initializes the ZeroMQ plugin.

        For SocketType.PUSH, the socket binds to the address.
        For SocketType.PULL, the socket connects to the address.
        """
        if self._initialized:
            return

        if self.socket_type == SocketType.PUSH:
            self._socket = self.context.socket(SocketType.PUSH)
            # Before bind(): ZeroMQ ignores a limit set on a bound socket.
            if self.hwm:
                self._socket.setsockopt(zmq.SNDHWM, self.hwm)
            self._socket.bind(self.address)
        elif self.socket_type == SocketType.PULL:
            self._socket = self.context.socket(SocketType.PULL)
            if self.hwm:
                self._socket.setsockopt(zmq.RCVHWM, self.hwm)
            self._socket.connect(self.address)
        else:
            raise ValueError("Unsupported socket type for ZeroMQPushPull plugin.")

        self._initialized = True

    def send(self, message: bytes, blocking: bool = True) -> None:
        """
        Sends a message using ZeroMQ PUSH socket.

        This method is only valid for SocketType.PUSH sockets.

        Args:
            message (bytes): The message to be sent.
            blocking (bool, optional): If True, the operation blocks until
                complete. If False, returns immediately and may raise
                zmq.error.Again if the message cannot be queued. Defaults to True.

        Raises:
            RuntimeError: If used with a SocketType.PULL socket.
            zmq.error.Again: If the message cannot be queued and blocking is False.
        """
        if self.socket_type != SocketType.PUSH:
            raise RuntimeError("Cannot send with a SocketType.PULL socket.")

        super().send(message, blocking)

    def _recv_with_flags(self, flags: int) -> bytes:
        if self.socket_type != SocketType.PULL:
            raise RuntimeError("Cannot receive with a SocketType.PUSH socket.")

        return super()._recv_with_flags(flags)


class ZeroMQRouterDealer(ZeroMQSocketPlugin):
    """
    ZeroMQ ROUTER/DEALER communication plugin.

    This plugin provides advanced request/reply routing using ZeroMQ ROUTER/DEALER sockets.
    ROUTER sockets can handle multiple clients and route messages based on client identity.
    DEALER sockets can connect to multiple services and load balance requests.

    A ROUTER socket needs the identity frame that `send_multipart()` and
    `recv_multipart()` expose; `send()` and `recv()` handle the single-frame case
    a DEALER uses.

    Example:
        >>> # Server side with ROUTER
        >>> router = ZeroMQRouterDealer("tcp://*:5555", SocketType.ROUTER)
        >>> router.initialize()
        >>> identity, message = router.recv_multipart()
        >>> router.send_multipart([identity, b"Response"])
        >>>
        >>> # Client side with DEALER
        >>> dealer = ZeroMQRouterDealer("tcp://localhost:5555", SocketType.DEALER)
        >>> dealer.initialize()
        >>> dealer.send(b"Request")
        >>> response = dealer.recv()

    Attributes:
        context (zmq.Context): The ZeroMQ context.
        socket (zmq.Socket): The ZeroMQ socket.

    """

    def __init__(
        self,
        address: str,
        socket_type: int,
        context: zmq.Context | None = None,
        identity: bytes | None = None,
        hwm: int | None = None,
        *,
        required: bool | None = None,
    ):
        """
        Initializes the ZeroMQ ROUTER/DEALER plugin.

        Args:
            address (str): The address to bind/connect the socket.
            socket_type (int): The type of ZeroMQ socket

                (SocketType.ROUTER or SocketType.DEALER).
            context (zmq.Context, optional): The ZeroMQ context. Defaults to None.
            identity (bytes, optional): The identity for DEALER socket. Defaults to None.
            hwm (int, optional): The high water mark for the socket. Defaults to None.
            required (bool, optional): Whether the agent fails to start when
                `initialize()` does. Defaults to None, which leaves the class
                attribute in charge: False unless a subclass says otherwise.
        """
        super().__init__(address, context, hwm, required=required)
        self.socket_type = socket_type
        self.identity = identity

    def initialize(self):
        """
        Initializes the ZeroMQ plugin.

        For SocketType.ROUTER, the socket binds to the address.
        For SocketType.DEALER, the socket connects to the address.
        """
        if self._initialized:
            return

        if self.socket_type == SocketType.ROUTER:
            self._socket = self.context.socket(SocketType.ROUTER)
            if self.hwm:
                self._socket.setsockopt(zmq.RCVHWM, self.hwm)
                self._socket.setsockopt(zmq.SNDHWM, self.hwm)
            self._socket.bind(self.address)
        elif self.socket_type == SocketType.DEALER:
            self._socket = self.context.socket(SocketType.DEALER)
            if self.identity:
                self._socket.setsockopt(zmq.IDENTITY, self.identity)
            if self.hwm:
                self._socket.setsockopt(zmq.RCVHWM, self.hwm)
                self._socket.setsockopt(zmq.SNDHWM, self.hwm)
            self._socket.connect(self.address)
        else:
            raise ValueError("Unsupported socket type for ZeroMQRouterDealer plugin.")

        self._initialized = True

    def send_multipart(self, message_parts: list[bytes], blocking: bool = True) -> None:
        """
        Sends a multipart message using ZeroMQ.

        This is particularly useful for ROUTER sockets which need to route messages
        based on client identity.

        Args:
            message_parts (list[bytes]): The list of message parts

                to be sent.
            blocking (bool, optional): If True, the operation blocks until
                complete. If False, returns immediately and may raise
                zmq.error.Again if the message cannot be queued. Defaults to True.

        Raises:
            zmq.error.Again: If the message cannot be queued and blocking is False.
        """
        if blocking:
            self.socket.send_multipart(message_parts)
        else:
            self.socket.send_multipart(message_parts, zmq.NOBLOCK)

    @overload
    def recv_multipart(
        self, blocking: bool = True, *, timeout: None = None
    ) -> list[bytes]: ...

    @overload
    def recv_multipart(
        self, blocking: bool = True, *, timeout: float
    ) -> list[bytes] | None: ...

    def recv_multipart(
        self, blocking: bool = True, *, timeout: float | None = None
    ) -> list[bytes] | None:
        """
        Receives a multipart message using ZeroMQ.

        This is particularly useful for ROUTER sockets which receive messages
        with client identity as the first part.

        Args:
            blocking (bool, optional): If True, the receive operation blocks until a
                message arrives. If False, the receive returns immediately and may
                raise zmq.error.Again if no message is available. Defaults to True.
            timeout (float, optional): The most seconds to wait, as in `recv()`.
                0 does not wait. Defaults to None, which leaves `blocking` in charge.

        Returns:
            list[bytes] | None: The received message parts, or None if nothing
                arrived within `timeout`.

        Raises:
            ValueError: If `timeout` is negative or not finite, or given together
                with `blocking=False`.
            zmq.error.Again: If no message is available and blocking is False.
        """
        return self._recv_waiting(self.socket.recv_multipart, blocking, timeout)


class ZeroMQPair(ZeroMQSocketPlugin):
    """
    ZeroMQ PAIR communication plugin.

    This plugin provides bidirectional communication using ZeroMQ PAIR sockets.
    PAIR sockets are designed for connecting two peers exclusively.

    There is no socket type to choose: `bind` decides which of the two peers
    binds and which connects.

    Example:
        >>> # Peer A
        >>> pair_a = ZeroMQPair("tcp://*:5555")
        >>> pair_a.initialize()
        >>> pair_a.send(b"Hello from A")
        >>> message = pair_a.recv()
        >>>
        >>> # Peer B
        >>> pair_b = ZeroMQPair("tcp://localhost:5555", bind=False)
        >>> pair_b.initialize()
        >>> message = pair_b.recv()
        >>> pair_b.send(b"Hello from B")

    Attributes:
        context (zmq.Context): The ZeroMQ context.
        socket (zmq.Socket): The ZeroMQ socket.

    """

    def __init__(
        self,
        address: str,
        bind: bool = True,
        context: zmq.Context | None = None,
        hwm: int | None = None,
        *,
        required: bool | None = None,
    ):
        """
        Initializes the ZeroMQ PAIR plugin.

        Args:
            address (str): The address to bind/connect the socket.
            bind (bool, optional): If True, binds to the address.

                If False, connects to the address. Defaults to True.
            context (zmq.Context, optional): The ZeroMQ context. Defaults to None.
            hwm (int, optional): The high water mark for the socket. Defaults to None.
            required (bool, optional): Whether the agent fails to start when
                `initialize()` does. Defaults to None, which leaves the class
                attribute in charge: False unless a subclass says otherwise.
        """
        super().__init__(address, context, hwm, required=required)
        self.bind = bind

    def initialize(self):
        """
        Initializes the ZeroMQ plugin.

        Creates a PAIR socket and either binds or connects based on configuration.
        """
        if self._initialized:
            return

        self._socket = self.context.socket(SocketType.PAIR)

        if self.hwm:
            self._socket.setsockopt(zmq.RCVHWM, self.hwm)
            self._socket.setsockopt(zmq.SNDHWM, self.hwm)

        if self.bind:
            self._socket.bind(self.address)
        else:
            self._socket.connect(self.address)

        self._initialized = True


class ZeroMQPoller(PluginProtocol):
    """
    ZeroMQ Poller utility for non-blocking operations across multiple sockets.

    This utility provides polling capabilities for multiple ZeroMQ sockets,
    allowing non-blocking operations and event-driven programming.

    It owns no socket of its own, which is why it does not build on
    `ZeroMQSocketPlugin`: it watches the sockets the other plugins expose.
    It owns no context either — a `zmq.Poller` needs none — so the `context`
    it is given is only kept for the caller to reach, never created and never
    terminated.

    Example:
        >>> # Create multiple sockets
        >>> pub = ZeroMQPubSub("tcp://*:5555", SocketType.PUB)
        >>> sub = ZeroMQPubSub("tcp://localhost:5555", SocketType.SUB)
        >>> pub.initialize()
        >>> sub.initialize()
        >>>
        >>> # Create poller and register sockets
        >>> poller = ZeroMQPoller()
        >>> poller.initialize()
        >>> poller.register(sub.socket, zmq.POLLIN)
        >>> poller.register(pub.socket, zmq.POLLOUT)
        >>>
        >>> # Poll for events
        >>> events = poller.poll(timeout=1000)  # 1 second timeout
        >>> for socket, event in events:
        >>>     if event & zmq.POLLIN:
        >>>         # Socket is ready for reading
        >>>         message = socket.recv(zmq.NOBLOCK)
        >>>     elif event & zmq.POLLOUT:
        >>>         # Socket is ready for writing
        >>>         socket.send(b"Hello", zmq.NOBLOCK)

    Attributes:
        context (zmq.Context | None): The context passed to the constructor,
            or None when none was. Nothing in this class reads it.
        poller (zmq.Poller): The ZeroMQ poller instance.

    """

    def __init__(self, context: zmq.Context | None = None):
        """
        Stores the given context, without ever creating one.

        A `zmq.Poller` takes no context: it watches sockets, and each of them
        already carries the context of the plugin that owns it. Building a
        context here allocated one that nothing used and nothing terminated,
        so every poller left a live `zmq.Context` — and the file descriptor it
        opens — behind for the lifetime of the process.

        The argument is kept so a poller can be declared next to the socket
        plugins from the same shared context, and so that context stays
        reachable through `self.context`.

        Args:
            context (zmq.Context, optional): The context the polled sockets
                belong to, stored as `self.context` and left otherwise
                untouched. Defaults to None, which leaves the attribute None:
                the poller never owns a context, so a context given to it
                stays the caller's to terminate.
        """
        self.context = context
        self._poller: zmq.Poller | None = None
        self._initialized = False

    def __getstate__(self) -> dict[str, Any]:
        """Refuse to copy a poller that holds a context of the caller's.

        Raises:
            ValueError: If a context was passed in.
        """
        if self.context is not None:
            raise _caller_context_error(self)
        return dict(vars(self))

    @property
    def poller(self) -> zmq.Poller:
        if not self._poller:
            raise RuntimeError(
                "Poller not initialized. Did you forget to call initialize?"
            )
        return self._poller

    def initialize(self):
        """
        Initializes the ZeroMQ poller.
        """
        if self._initialized:
            return

        self._poller = zmq.Poller()
        self._initialized = True

    def register(self, socket: zmq.Socket, flags: int = zmq.POLLIN) -> None:
        """
        Registers a socket with the poller.

        Args:
            socket (zmq.Socket): The socket to register.
            flags (int, optional): The polling flags (zmq.POLLIN, zmq.POLLOUT, or both).
                                  Defaults to zmq.POLLIN.
        """
        self.poller.register(socket, flags)

    def unregister(self, socket: zmq.Socket) -> None:
        """
        Unregisters a socket from the poller.

        Args:
            socket (zmq.Socket): The socket to unregister.
        """
        self.poller.unregister(socket)

    def poll(self, timeout: int | None = None) -> list[tuple[zmq.Socket, int]]:
        """
        Polls for events on registered sockets.

        Args:
            timeout (int, optional): The timeout in milliseconds, while `recv()` of the
                                   other plugins takes seconds. If None, blocks indefinitely.
                                   If 0, returns immediately (non-blocking).
                                   Defaults to None.

        Returns:
            list[tuple[zmq.Socket, int]]: A list of (socket, event) tuples where
                                         event is a bitmask of zmq.POLLIN, zmq.POLLOUT, etc.
        """
        return self.poller.poll(timeout)

    def finalize(self):
        """
        Finalizes the ZeroMQ poller.

        Drops the poller and its registrations. There is no context to
        terminate: the poller never creates one, and one handed to it belongs
        to the caller, exactly as it does for `ZeroMQSocketPlugin`.
        """
        if self._poller:
            # Note: zmq.Poller doesn't have a close method, just clear registered sockets
            self._poller = None
        self._initialized = False
