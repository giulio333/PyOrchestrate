import threading
import unittest
import pytest
import psutil
import zmq
import time
from PyOrchestrate.core.plugins.com import (
    ZeroMQPubSub,
    ZeroMQReqRep,
    ZeroMQPushPull,
    ZeroMQRouterDealer,
    ZeroMQPair,
    ZeroMQPoller,
    ZeroMQSocketPlugin,
    SocketType,
)
from test.processes import WINDOWS
from test.submitting import free_address


class TestZeroMQPubSub(unittest.TestCase):

    def test_invalid_socket_type(self):
        # Only zmq.PUB and zmq.SUB are supported.
        with self.assertRaises(ValueError):
            plugin = ZeroMQPubSub(free_address(), zmq.REQ)
            plugin.initialize()

    def _connected_pair(self, topic=b""):
        """Return a PUB and a SUB connected to it.

        The publisher binds first, on a port the system picks. A subscriber
        that connects before the publisher exists can reach some other socket
        on that port, and ZeroMQ never reconnects after an incompatible peer.
        """
        pub = ZeroMQPubSub("tcp://127.0.0.1:*", zmq.PUB)
        self.addCleanup(pub.finalize)
        pub.initialize()

        sub = ZeroMQPubSub(pub.socket.last_endpoint.decode(), zmq.SUB, topic)
        self.addCleanup(sub.finalize)
        sub.initialize()
        return pub, sub

    def _receive(self, sub, send):
        """Call `send` until `sub` gets a message, and return that message.

        PUB drops what it sends before the subscription arrives, so a single
        send followed by a blocking recv() can wait forever.
        """
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            send()
            if sub.socket.poll(timeout=100):
                return sub.recv(blocking=False)
        self.fail("the subscriber never received the message")

    def test_pub_sub_send_receive(self):
        pub, sub = self._connected_pair()
        message = b"Hello, ZeroMQ!"

        self.assertEqual(self._receive(sub, lambda: pub.send(message)), message)

    def test_pub_sub_subscribe_topic(self):
        pub, sub = self._connected_pair(topic=b"test")
        message = b"Hello, ZeroMQ with topic!"

        def send():
            pub.send(b"filtered out", topic=b"other")
            pub.send(message, topic=b"test")

        self.assertEqual(self._receive(sub, send), message)

    def test_send_matches_the_base_class_signature(self):
        # A caller holding a ZeroMQSocketPlugin reference passes blocking
        # second; on this subclass that used to land in the topic parameter.
        publisher, sub = self._connected_pair()
        pub: ZeroMQSocketPlugin = publisher
        message = b"sent through the base signature"

        self.assertEqual(self._receive(sub, lambda: pub.send(message, False)), message)

    def test_topic_is_keyword_only_with_a_deprecated_positional_form(self):
        # The 0.3.0 call send(message, topic) keeps working and warns,
        # rather than silently reading the topic as the blocking flag.
        topic = b"legacy"
        pub, sub = self._connected_pair(topic=topic)
        message = b"Hello from the deprecated call"

        def send():
            with self.assertWarns(DeprecationWarning):
                pub.send(message, topic)

        self.assertEqual(self._receive(sub, send), message)

        # The third positional argument the old signature accepted is gone.
        with self.assertRaises(TypeError):
            pub.send(message, topic, False)


class TestZeroMQRouterDealer(unittest.TestCase):

    def test_invalid_socket_type(self):
        # Only SocketType.ROUTER and SocketType.DEALER are supported.
        with self.assertRaises(ValueError):
            plugin = ZeroMQRouterDealer(free_address(), SocketType.PUB)
            plugin.initialize()

    def test_router_dealer_communication(self):
        address = free_address()

        # Initialize the ROUTER first (server)
        router = ZeroMQRouterDealer(address, SocketType.ROUTER)
        router.initialize()

        # Initialize the DEALER (client)
        dealer = ZeroMQRouterDealer(address, SocketType.DEALER, identity=b"client1")
        dealer.initialize()

        # Allow connection to establish
        time.sleep(0.1)

        # Send message from DEALER to ROUTER
        test_message = b"Hello from DEALER"
        dealer.send(test_message)

        # Receive on ROUTER (should include client identity)
        time.sleep(0.1)
        message_parts = router.recv_multipart()
        self.assertEqual(len(message_parts), 2)
        client_identity = message_parts[0]
        received_message = message_parts[1]
        self.assertEqual(received_message, test_message)

        # Send reply from ROUTER to DEALER
        reply_message = b"Hello from ROUTER"
        router.send_multipart([client_identity, reply_message])

        # Receive reply on DEALER
        time.sleep(0.1)
        received_reply = dealer.recv()
        self.assertEqual(received_reply, reply_message)

        # Finalize both plugins
        router.finalize()
        dealer.finalize()

    def test_non_blocking_operations(self):
        address = free_address()

        router = ZeroMQRouterDealer(address, SocketType.ROUTER)
        router.initialize()

        dealer = ZeroMQRouterDealer(address, SocketType.DEALER)
        dealer.initialize()

        time.sleep(0.1)

        # Test non-blocking send
        dealer.send(b"test", blocking=False)

        # Test non-blocking receive with no message available
        with self.assertRaises(zmq.error.Again):
            dealer.recv(blocking=False)

        router.finalize()
        dealer.finalize()


class TestZeroMQPair(unittest.TestCase):

    def test_pair_communication(self):
        address = free_address()

        # Initialize first PAIR socket (bind)
        pair_a = ZeroMQPair(address, bind=True)
        pair_a.initialize()

        # Initialize second PAIR socket (connect)
        pair_b = ZeroMQPair(address, bind=False)
        pair_b.initialize()

        # Allow connection to establish
        time.sleep(0.1)

        # Test bidirectional communication
        message_a = b"Hello from A"
        pair_a.send(message_a)
        time.sleep(0.1)
        received_by_b = pair_b.recv()
        self.assertEqual(received_by_b, message_a)

        message_b = b"Hello from B"
        pair_b.send(message_b)
        time.sleep(0.1)
        received_by_a = pair_a.recv()
        self.assertEqual(received_by_a, message_b)

        # Finalize both plugins
        pair_a.finalize()
        pair_b.finalize()

    def test_non_blocking_operations(self):
        address = free_address()

        pair_a = ZeroMQPair(address, bind=True)
        pair_a.initialize()

        pair_b = ZeroMQPair(address, bind=False)
        pair_b.initialize()

        time.sleep(0.1)

        # Test non-blocking send
        pair_a.send(b"test", blocking=False)

        # Test non-blocking receive with no message available
        with self.assertRaises(zmq.error.Again):
            pair_a.recv(blocking=False)

        pair_a.finalize()
        pair_b.finalize()


class TestZeroMQPoller(unittest.TestCase):

    def test_poller_basic_functionality(self):
        address = free_address()

        # Create PUB/SUB sockets
        pub = ZeroMQPubSub(address, SocketType.PUB)
        sub = ZeroMQPubSub(address, SocketType.SUB, subscribe_topic=b"")

        pub.initialize()
        sub.initialize()

        # Create poller
        poller = ZeroMQPoller()
        poller.initialize()

        # Register SUB socket for reading
        poller.register(sub.socket, zmq.POLLIN)

        # Poll with timeout (should return empty list)
        events = poller.poll(timeout=100)  # 100ms timeout
        self.assertEqual(len(events), 0)

        # Send a message until there is an event: PUB drops what it sends before
        # the subscription arrives.
        deadline = time.monotonic() + 10
        while not events and time.monotonic() < deadline:
            pub.send(b"test message")
            events = poller.poll(timeout=100)
        self.assertEqual(len(events), 1)
        socket, event = events[0]
        self.assertEqual(socket, sub.socket)
        self.assertTrue(event & zmq.POLLIN)

        # Read the message
        message = sub.recv()
        self.assertEqual(message, b"test message")

        # Finalize everything
        poller.finalize()
        pub.finalize()
        sub.finalize()

    def test_poller_unregister(self):
        address = free_address()

        pub = ZeroMQPubSub(address, SocketType.PUB)
        sub = ZeroMQPubSub(address, SocketType.SUB, subscribe_topic=b"")

        pub.initialize()
        sub.initialize()

        poller = ZeroMQPoller()
        poller.initialize()

        # Register and then unregister
        poller.register(sub.socket, zmq.POLLIN)
        poller.unregister(sub.socket)

        time.sleep(0.1)

        # Send message
        pub.send(b"test message")
        time.sleep(0.1)

        # Poll should return empty since socket is unregistered
        events = poller.poll(timeout=100)
        self.assertEqual(len(events), 0)

        poller.finalize()
        pub.finalize()
        sub.finalize()


class TestEnhancedNonBlockingOperations(unittest.TestCase):

    def test_pubsub_non_blocking(self):
        address = free_address()

        pub = ZeroMQPubSub(address, SocketType.PUB)
        sub = ZeroMQPubSub(address, SocketType.SUB, subscribe_topic=b"")

        pub.initialize()
        sub.initialize()

        time.sleep(0.1)

        # Test non-blocking receive with no message available.
        # Asserted BEFORE sending anything: checking it after a send would be a
        # race against delivery, not a test of the non-blocking behaviour.
        with self.assertRaises(zmq.error.Again):
            sub.recv(blocking=False)

        # Test non-blocking send. Delivery is deliberately not asserted here:
        # PUB drops messages for subscribers whose subscription has not
        # propagated yet, so any such assertion would be flaky by design.
        pub.send(b"test", blocking=False)

        pub.finalize()
        sub.finalize()

    def test_reqrep_non_blocking(self):
        address = free_address()

        rep = ZeroMQReqRep(address, SocketType.REP)
        req = ZeroMQReqRep(address, SocketType.REQ)

        rep.initialize()
        req.initialize()

        time.sleep(0.1)

        # Test non-blocking send
        req.send(b"test", blocking=False)

        # Test non-blocking receive with no message available
        with self.assertRaises(zmq.error.Again):
            req.recv(blocking=False)

        rep.finalize()
        req.finalize()

    def test_pushpull_non_blocking(self):
        address = free_address()

        push = ZeroMQPushPull(address, SocketType.PUSH)
        pull = ZeroMQPushPull(address, SocketType.PULL)

        push.initialize()
        pull.initialize()

        # Let the PULL connection register: a PUSH with no connected peer
        # raises Again on a non-blocking send, which is not what is tested here.
        time.sleep(0.1)

        # Test non-blocking receive with no message available.
        # Asserted BEFORE sending anything. Doing it after a send raced the
        # delivery: PUSH/PULL queues reliably, so the message does arrive and
        # whether it had arrived yet depended on timing.
        with self.assertRaises(zmq.error.Again):
            pull.recv(blocking=False)

        # Test non-blocking send
        push.send(b"test", blocking=False)

        # The message is queued, so it does arrive: wait for it instead of
        # asserting on an arbitrary sleep.
        self.assertTrue(pull.socket.poll(timeout=5000), "message never arrived")
        self.assertEqual(pull.recv(blocking=False), b"test")

        push.finalize()
        pull.finalize()


class TestHighWaterMark(unittest.TestCase):
    """The `hwm` of the constructor limits the messages a socket keeps."""

    def test_a_push_socket_is_full_at_its_hwm(self):
        # The option was set after bind(), where ZeroMQ ignores it: the socket
        # kept its default of 1000 messages. Over inproc nothing else buffers, so
        # the room is exactly the limit of the two ends together.
        context = zmq.Context()
        self.addCleanup(context.destroy, linger=0)
        address = "inproc://high-water-mark"
        push = ZeroMQPushPull(address, SocketType.PUSH, context=context, hwm=10)
        pull = ZeroMQPushPull(address, SocketType.PULL, context=context, hwm=5)
        push.initialize()
        pull.initialize()

        sent = 0
        with self.assertRaises(zmq.error.Again):
            for _ in range(2000):
                push.send(b"task", blocking=False)
                sent += 1

        self.assertEqual(sent, 15)


class TestFinalizeWithoutInitialize(unittest.TestCase):
    """finalize() must be a no-op when initialize() never ran or failed."""

    def _uninitialized_plugins(self):
        address = free_address()
        return [
            ZeroMQPubSub(address, SocketType.PUB),
            ZeroMQReqRep(address, SocketType.REQ),
            ZeroMQPushPull(address, SocketType.PUSH),
            ZeroMQRouterDealer(address, SocketType.ROUTER),
            ZeroMQPair(address),
            ZeroMQPoller(),
        ]

    def test_finalize_without_initialize_does_not_raise(self):
        # The socket property raises when _socket is None, so an unguarded
        # finalize() turned a plugin that never started into a RuntimeError.
        for plugin in self._uninitialized_plugins():
            with self.subTest(plugin=type(plugin).__name__):
                plugin.finalize()
                self.assertFalse(plugin._initialized)
                if plugin.context is not None:
                    # The poller holds no context of its own to release.
                    plugin.context.term()

    def test_finalize_after_failed_initialize_does_not_raise(self):
        plugin = ZeroMQPubSub(free_address(), SocketType.REQ)

        with self.assertRaises(ValueError):
            plugin.initialize()

        plugin.finalize()
        plugin.context.term()

    def test_finalize_is_idempotent(self):
        plugin = ZeroMQPubSub(free_address(), SocketType.PUB)
        plugin.initialize()

        plugin.finalize()
        plugin.finalize()

        self.assertFalse(plugin._initialized)


class TestFinalizeWithUndeliveredMessage(unittest.TestCase):
    """finalize() must return even when a queued message can never leave."""

    def _finalize_within(self, plugin, timeout):
        finalized = threading.Event()

        def finalize():
            plugin.finalize()
            finalized.set()

        started = time.monotonic()
        # A daemon thread, so a regression fails the test instead of hanging it.
        threading.Thread(target=finalize, daemon=True).start()
        self.assertTrue(
            finalized.wait(timeout=timeout),
            "finalize() is still waiting for a message nobody will receive",
        )
        return time.monotonic() - started

    @pytest.mark.slow
    def test_finalize_returns_when_the_peer_is_gone(self):
        # ZeroMQ lingers forever by default, so terminating the context waited
        # for the peer to come back. The CI job hung here for six hours when a
        # peer closed before the message sent to it had left the queue.
        address = free_address()
        plugins = [
            ZeroMQReqRep(address, SocketType.REQ),
            ZeroMQRouterDealer(address, SocketType.DEALER),
            ZeroMQPair(address, bind=False),
        ]

        for plugin in plugins:
            with self.subTest(plugin=type(plugin).__name__):
                plugin.initialize()
                plugin.send(b"nobody is listening")

                self._finalize_within(plugin, timeout=5)

                self.assertTrue(plugin.context.closed)

    def test_shared_context_terminates_after_finalize(self):
        # The caller terminates a shared context, and must not inherit the wait.
        context = zmq.Context()
        plugin = ZeroMQPair(free_address(), bind=False, context=context)
        plugin.initialize()
        plugin.send(b"nobody is listening")
        plugin.finalize()

        worker = threading.Thread(target=context.term, daemon=True)
        worker.start()
        worker.join(timeout=5)

        self.assertFalse(worker.is_alive(), "context.term() is still waiting")

    def test_finalize_still_delivers_to_a_live_peer(self):
        # Dropping the queue outright would end the hang too, and lose the last
        # message of every agent that sends one right before stopping.
        address = free_address()
        receiver = ZeroMQPair(address)
        receiver.initialize()
        sender = ZeroMQPair(address, bind=False)
        sender.initialize()

        sender.send(b"last words")
        sender.finalize()

        self.assertTrue(receiver.socket.poll(timeout=5000), "message was dropped")
        self.assertEqual(receiver.recv(blocking=False), b"last words")
        receiver.finalize()

    @pytest.mark.slow
    def test_finalize_honours_a_linger_set_by_the_caller(self):
        plugin = ZeroMQPair(free_address(), bind=False)
        plugin.initialize()
        plugin.setsockopt(zmq.LINGER, 2000)
        plugin.send(b"nobody is listening")

        elapsed = self._finalize_within(plugin, timeout=6)

        self.assertGreater(elapsed, 1.5)

    def test_finalize_accepts_a_socket_the_caller_closed(self):
        plugin = ZeroMQPair(free_address())
        plugin.initialize()
        plugin.socket.close()

        plugin.finalize()

        self.assertTrue(plugin.context.closed)

    def test_finalize_accepts_a_context_being_terminated(self):
        # term() waits for the socket, and finalize() is what releases it.
        context = zmq.Context()
        plugin = ZeroMQPair(free_address(), context=context)
        plugin.initialize()
        worker = threading.Thread(target=context.term, daemon=True)
        worker.start()
        with self.assertRaises(zmq.ContextTerminated):
            plugin.recv()

        plugin.finalize()

        worker.join(timeout=5)
        self.assertFalse(worker.is_alive(), "context.term() is still waiting")


class _BindsBeforeKeeping(ZeroMQSocketPlugin):
    """A subclass that stores its socket only once it is bound."""

    def initialize(self):
        if self._initialized:
            return
        bound = self.context.socket(zmq.PUSH)
        bound.bind(self.address)
        self._socket = bound
        self._initialized = True


class TestFinalizeAfterFailedInitialize(unittest.TestCase):
    """What a failed initialize() leaves behind must not block or poison."""

    def setUp(self):
        self.holder = zmq.Context()
        self.taken = self.holder.socket(zmq.PUSH)
        port = self.taken.bind_to_random_port("tcp://127.0.0.1")
        self.address = f"tcp://127.0.0.1:{port}"

    def tearDown(self):
        self._free_the_port()

    def _free_the_port(self):
        self.taken.close(linger=0)
        self.holder.term()

    def test_finalize_does_not_wait_for_a_socket_the_plugin_did_not_keep(self):
        # The exception's traceback keeps the unstored socket alive while the
        # plugin manager finalizes, so term() waited for it forever.
        plugin = _BindsBeforeKeeping(self.address)
        finished = threading.Event()

        def start_and_clean_up():
            try:
                plugin.initialize()
            except zmq.ZMQError:
                plugin.finalize()
                finished.set()

        # A daemon thread, so a regression fails the test instead of hanging it.
        threading.Thread(target=start_and_clean_up, daemon=True).start()

        self.assertTrue(finished.wait(timeout=5), "finalize() is still waiting")

    def test_initialize_can_be_retried_once_the_port_is_free(self):
        plugin = ZeroMQPushPull(self.address, SocketType.PUSH)
        with self.assertRaises(zmq.ZMQError):
            plugin.initialize()
        plugin.finalize()
        self._free_the_port()

        plugin.initialize()

        self.assertFalse(plugin.socket.closed)
        plugin.finalize()


class TestContextOwnership(unittest.TestCase):
    """finalize() terminates the context only when the plugin created it."""

    def test_own_context_is_terminated(self):
        # A plugin that built its own context is the only one that can free it.
        plugin = ZeroMQPair(free_address())
        plugin.initialize()

        plugin.finalize()

        self.assertTrue(plugin.context.closed)

    def test_caller_context_survives_finalize(self):
        # Terminating a context the caller owns left every sibling plugin with
        # a dead context: the next socket raised "Context was terminated".
        # An address each: ZeroMQ frees a port some time after close(), and a
        # failed bind left a socket open for context.term() to wait on forever.
        context = zmq.Context()
        plugins = [
            ZeroMQPubSub("inproc://pubsub", SocketType.PUB, context=context),
            ZeroMQReqRep("inproc://reqrep", SocketType.REP, context=context),
            ZeroMQPushPull("inproc://pushpull", SocketType.PUSH, context=context),
            ZeroMQRouterDealer("inproc://router", SocketType.ROUTER, context=context),
            ZeroMQPair("inproc://pair", context=context),
        ]

        for plugin in plugins:
            with self.subTest(plugin=type(plugin).__name__):
                plugin.initialize()
                plugin.finalize()

                self.assertFalse(context.closed)
                sibling = context.socket(zmq.PAIR)
                sibling.close()

        context.term()

    def test_finalize_does_not_wait_on_a_sibling_socket(self):
        # zmq.Context.term() blocks until every socket in the context is
        # closed, so terminating a shared context hung the first plugin to
        # finalize for as long as its sibling held a socket open.
        context = zmq.Context()
        first = ZeroMQPair(free_address(), context=context)
        sibling = ZeroMQPair(free_address(), context=context)
        first.initialize()
        sibling.initialize()

        finalized = threading.Event()

        def finalize_first():
            first.finalize()
            finalized.set()

        worker = threading.Thread(target=finalize_first, daemon=True)
        worker.start()

        self.assertTrue(
            finalized.wait(timeout=5),
            "finalize() blocked on the socket still held by the sibling plugin",
        )

        sibling.finalize()
        context.term()

    def test_poller_creates_no_context(self):
        # The poller allocated a context nothing read: initialize() only
        # builds a zmq.Poller, which needs none, and finalize() never
        # terminated it.
        poller = ZeroMQPoller()

        self.assertIsNone(poller.context)

    def test_poller_leaks_no_file_descriptor(self):
        # What the unused context cost: one live zmq.Context, and the
        # descriptor it opens, per poller. A poller declared in a Plugin class
        # is held for the lifetime of the process, so nothing ever collected
        # them.
        process = psutil.Process()
        opened = process.num_handles if WINDOWS else process.num_fds
        before = opened()

        pollers = [ZeroMQPoller() for _ in range(32)]
        for poller in pollers:
            poller.initialize()
            poller.finalize()

        # A descriptor from an earlier test being reaped shifts the count
        # either way, so the assertion is on the order of magnitude rather
        # than on equality: the leak grew it by one per poller.
        self.assertLess(opened() - before, len(pollers) // 4)

    def test_poller_context_survives_finalize(self):
        # A context handed to the poller is the caller's, exactly as it is for
        # a socket plugin: the poller stores it and touches nothing else.
        context = zmq.Context()
        poller = ZeroMQPoller(context=context)
        poller.initialize()

        poller.finalize()

        self.assertIs(poller.context, context)
        self.assertFalse(context.closed)
        context.term()


class TestZeroMQSocketPlugin(unittest.TestCase):
    """The base the socket plugins share, and what a subclass has to provide."""

    def test_socket_property_raises_before_initialize(self):
        # Every plugin used to carry its own copy of this guard, and
        # ZeroMQPubSub's copy worded the message differently from the others.
        address = free_address()
        plugins = [
            ZeroMQPubSub(address, SocketType.PUB),
            ZeroMQReqRep(address, SocketType.REQ),
            ZeroMQPushPull(address, SocketType.PUSH),
            ZeroMQRouterDealer(address, SocketType.ROUTER),
            ZeroMQPair(address),
        ]

        for plugin in plugins:
            with self.subTest(plugin=type(plugin).__name__):
                with self.assertRaises(RuntimeError) as ctx:
                    plugin.socket
                self.assertEqual(
                    str(ctx.exception),
                    "Socket not initialized. Did you forget to call initialize?",
                )
                plugin.context.term()

    def test_initialize_is_the_only_required_override(self):
        # A subclass that implements initialize() inherits a working socket,
        # send, recv, finalize and set_owner.
        class ZeroMQPairSubclass(ZeroMQSocketPlugin):

            def initialize(self):
                if self._initialized:
                    return
                self._socket = self.context.socket(SocketType.PAIR)
                self._socket.bind(self.address)
                self._initialized = True

        context = zmq.Context()
        address = free_address()
        server = ZeroMQPairSubclass(address, context=context)
        server.initialize()

        client = context.socket(zmq.PAIR)
        client.connect(address)
        time.sleep(0.2)

        server.send(b"from the subclass")
        self.assertEqual(client.recv(), b"from the subclass")

        client.send(b"to the subclass")
        self.assertEqual(server.recv(), b"to the subclass")

        client.close()
        server.finalize()
        self.assertFalse(server._initialized)
        context.term()

    def test_subclass_without_initialize_cannot_be_instantiated(self):
        class Incomplete(ZeroMQSocketPlugin):
            pass

        with self.assertRaises(TypeError):
            Incomplete(free_address())

    def test_set_owner_defaults_to_a_no_op(self):
        # PluginProtocol.set_owner is no longer abstract: the plugins that
        # ignore the owner do not have to restate it.
        plugin = ZeroMQPair(free_address())

        self.assertIsNone(plugin.set_owner(object()))

        plugin.context.term()

    def test_setsockopt_is_available_on_every_socket_plugin(self):
        plugin = ZeroMQPubSub(free_address(), SocketType.SUB)
        plugin.initialize()

        plugin.setsockopt(zmq.SUBSCRIBE, b"topic")

        plugin.finalize()


if __name__ == "__main__":
    unittest.main()
