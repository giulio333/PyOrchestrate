"""`recv()` and `recv_multipart()` of the ZeroMQ plugins with a time limit."""

from threading import Timer
import time

import pytest
import zmq

from PyOrchestrate.plugins import (
    SocketType,
    ZeroMQPair,
    ZeroMQPubSub,
    ZeroMQPushPull,
    ZeroMQReqRep,
    ZeroMQRouterDealer,
)

LONG = 30.0
"""Seconds that no test waits to the end: a message, or an error, comes first."""
ANY_PORT = "tcp://127.0.0.1:*"


@pytest.fixture
def opened():
    """Open plugins, and close them all at the end."""
    plugins = []

    def open_(plugin):
        plugins.append(plugin)
        plugin.initialize()
        return plugin

    yield open_
    for plugin in plugins:
        plugin.setsockopt(zmq.LINGER, 0)
        plugin.finalize()


def endpoint(plugin) -> str:
    return plugin.socket.last_endpoint.decode()


def pair(open_):
    here = open_(ZeroMQPair(ANY_PORT))
    return here, open_(ZeroMQPair(endpoint(here), bind=False))


def receivers(open_):
    """One plugin of each kind, which nobody sends anything to."""
    pub = open_(ZeroMQPubSub(ANY_PORT, SocketType.PUB))
    push = open_(ZeroMQPushPull(ANY_PORT, SocketType.PUSH))
    router = open_(ZeroMQRouterDealer(ANY_PORT, SocketType.ROUTER))
    return {
        "sub": open_(ZeroMQPubSub(endpoint(pub), SocketType.SUB)).recv,
        "rep": open_(ZeroMQReqRep(ANY_PORT, SocketType.REP)).recv,
        "pull": open_(ZeroMQPushPull(endpoint(push), SocketType.PULL)).recv,
        "dealer": open_(ZeroMQRouterDealer(endpoint(router), SocketType.DEALER)).recv,
        "router": router.recv_multipart,
        "pair": pair(open_)[0].recv,
    }


KINDS = ["sub", "rep", "pull", "dealer", "router", "pair"]


@pytest.mark.parametrize("kind", KINDS)
def test_nothing_in_time_is_none(opened, kind):
    receive = receivers(opened)[kind]
    started = time.monotonic()

    assert receive(timeout=0.1) is None
    assert time.monotonic() - started >= 0.1


@pytest.mark.parametrize("kind", KINDS)
def test_zero_does_not_wait(opened, kind):
    assert receivers(opened)[kind](timeout=0) is None


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("wrong", [-1, -0.001, float("nan"), float("inf")])
def test_a_time_that_is_not_one_is_refused(opened, kind, wrong):
    with pytest.raises(ValueError, match="timeout"):
        receivers(opened)[kind](timeout=wrong)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("timeout", [0, 0.5])
def test_a_timeout_does_not_go_with_blocking_false(opened, kind, timeout):
    with pytest.raises(ValueError, match="blocking"):
        receivers(opened)[kind](blocking=False, timeout=timeout)


def test_the_message_ends_the_wait(opened):
    here, there = pair(opened)
    started = time.monotonic()
    # It comes while the other side is waiting, or before: both have to work.
    later = Timer(0.1, there.send, [b"hello"])
    later.start()
    try:
        assert here.recv(timeout=LONG) == b"hello"
    finally:
        later.join()
    assert time.monotonic() - started < LONG / 2


def test_an_empty_message_is_not_none(opened):
    here, there = pair(opened)
    there.send(b"")

    assert here.recv(timeout=LONG) == b""


def test_a_very_short_time_is_still_a_wait(opened):
    here, there = pair(opened)
    there.send(b"first")
    assert here.recv(timeout=LONG) == b"first"

    # Less than the millisecond ZeroMQ counts in.
    started = time.monotonic()
    assert here.recv(timeout=0.0005) is None
    assert time.monotonic() - started >= 0.0005


def test_the_topic_is_left_out(opened):
    pub = opened(ZeroMQPubSub(ANY_PORT, SocketType.PUB))
    sub = opened(ZeroMQPubSub(endpoint(pub), SocketType.SUB, b"news"))
    deadline = time.monotonic() + LONG
    message = None
    # PUB drops what it sends before the subscription arrives.
    while message is None and time.monotonic() < deadline:
        pub.send(b"hello", topic=b"news")
        message = sub.recv(timeout=0.05)

    assert message == b"hello"


def test_a_router_gets_every_frame(opened):
    router = opened(ZeroMQRouterDealer(ANY_PORT, SocketType.ROUTER))
    dealer = opened(
        ZeroMQRouterDealer(endpoint(router), SocketType.DEALER, identity=b"me")
    )
    dealer.send_multipart([b"one", b"two"])

    assert router.recv_multipart(timeout=LONG) == [b"me", b"one", b"two"]


def test_a_push_socket_refuses_at_once(opened):
    push = opened(ZeroMQPushPull(ANY_PORT, SocketType.PUSH))

    with pytest.raises(RuntimeError, match="Cannot receive"):
        push.recv(timeout=LONG)


def test_blocking_false_still_raises(opened):
    here, _ = pair(opened)

    with pytest.raises(zmq.Again):
        here.recv(blocking=False)


def request_and_reply(open_):
    rep = open_(ZeroMQReqRep(ANY_PORT, SocketType.REP))
    return open_(ZeroMQReqRep(endpoint(rep), SocketType.REQ)), rep


@pytest.mark.parametrize("timeout", [0, LONG])
def test_a_socket_that_may_not_receive_says_so(opened, timeout):
    """ZeroMQ tells such a socket apart from one with no message only on a read."""
    req, rep = request_and_reply(opened)
    with pytest.raises(zmq.ZMQError, match="current state"):
        req.recv(timeout=timeout)

    req.send(b"question")
    assert rep.recv(timeout=LONG) == b"question"
    with pytest.raises(zmq.ZMQError, match="current state"):
        rep.recv(timeout=timeout)


def test_a_req_socket_waits_again_for_a_late_reply(opened):
    req, rep = request_and_reply(opened)
    req.send(b"question")
    assert rep.recv(timeout=LONG) == b"question"
    assert req.recv(timeout=0.05) is None

    with pytest.raises(zmq.ZMQError, match="current state"):
        req.send(b"another")

    rep.send(b"answer")
    assert req.recv(timeout=LONG) == b"answer"
    req.send(b"another")


def test_a_relaxed_req_socket_sends_again_without_a_reply(opened):
    """The way out that the page on ZeroMQReqRep gives."""
    req, rep = request_and_reply(opened)
    req.setsockopt(zmq.REQ_RELAXED, 1)
    req.setsockopt(zmq.REQ_CORRELATE, 1)
    req.send(b"first")
    assert rep.recv(timeout=LONG) == b"first"
    assert req.recv(timeout=0) is None

    req.send(b"second")
    rep.send(b"answer to the first")
    assert rep.recv(timeout=LONG) == b"second"
    rep.send(b"answer to the second")
    assert req.recv(timeout=LONG) == b"answer to the second"
