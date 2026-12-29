"""The channel of the commands: `CommandServer` and `CommandConnection`."""

import gc
import json
import multiprocessing
import threading
import time
import warnings
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import pytest
import zmq

from PyOrchestrate.core.utilities.messaging import (
    CommandConnection,
    CommandServer,
    ServiceMessage,
)
from test.submitting import free_address


@pytest.fixture
def server() -> Iterator[CommandServer]:
    server = CommandServer(free_address())
    yield server
    server.close()


@pytest.fixture
def client(server: CommandServer) -> Iterator[CommandConnection]:
    client = CommandConnection(server.address)
    yield client
    client.close()


def command(name: str) -> ServiceMessage:
    return ServiceMessage.create_command("client", name)


def answer_to(request: ServiceMessage, text: str) -> ServiceMessage:
    return ServiceMessage.create_command_response(
        "server",
        "success",
        data={"text": text},
        request_id=request.payload["request_id"],
    )


def in_thread(function: Callable[[], Any]) -> threading.Thread:
    thread = threading.Thread(target=function, daemon=True)
    thread.start()
    return thread


class Asking:
    """A client that waits for its answer in a thread of its own."""

    def __init__(self, address: str, name: str) -> None:
        self.request = command(name)
        self.answer: ServiceMessage | None = None
        self._address = address
        self._thread = in_thread(self._ask)

    def _ask(self) -> None:
        client = CommandConnection(self._address)
        self.answer = client.send_and_receive(self.request, timeout=10.0)
        client.close()

    def text(self) -> str:
        self._thread.join(10)
        assert self.answer is not None
        return self.answer.payload["data"]["text"]


def test_a_request_gets_its_answer(server):
    asking = Asking(server.address, "ps")

    identity, request = server.receive(timeout=5.0)
    assert request.payload == asking.request.payload
    server.send_to(identity, answer_to(request, "done"))

    assert asking.text() == "done"


def test_every_client_can_be_answered_later_and_in_any_order(server):
    asking = {name: Asking(server.address, name) for name in ("a", "b", "c")}
    received = [server.receive(timeout=5.0) for _ in asking]

    for identity, request in reversed(received):
        server.send_to(identity, answer_to(request, request.payload["command"]))

    assert {name: one.text() for name, one in asking.items()} == {
        "a": "a",
        "b": "b",
        "c": "c",
    }


def test_a_late_answer_is_not_taken_for_the_one_to_the_next_request(server, client):
    assert client.send_and_receive(command("slow"), timeout=0.1) is None
    identity, slow = server.receive(timeout=5.0)

    def answer_both() -> None:
        _, fast = server.receive(timeout=5.0)
        server.send_to(identity, answer_to(slow, "slow"))
        server.send_to(identity, answer_to(fast, "fast"))

    answering = in_thread(answer_both)
    answer = client.send_and_receive(command("fast"), timeout=5.0)
    answering.join(5)

    assert answer is not None
    assert answer.payload["data"] == {"text": "fast"}


def test_the_answers_to_other_requests_do_not_make_the_wait_longer(server, client):
    client.send_and_receive(command("slow"), timeout=0.05)
    identity, slow = server.receive(timeout=5.0)
    stop = threading.Event()

    def repeat() -> None:
        while not stop.wait(0.05):
            server.send_to(identity, answer_to(slow, "slow"))

    repeating = in_thread(repeat)
    started = time.monotonic()
    answer = client.send_and_receive(command("fast"), timeout=0.4)
    elapsed = time.monotonic() - started
    stop.set()
    repeating.join(5)

    assert answer is None
    assert 0.35 <= elapsed < 2.0


def test_an_answer_that_names_no_request_is_taken(server, client):
    """The one to a refused message: the server could not read its `request_id`."""

    def refuse() -> None:
        identity, _ = server.receive(timeout=5.0)
        server.send_to(
            identity, ServiceMessage.create_command_response("server", "error", 400)
        )

    refusing = in_thread(refuse)
    answer = client.send_and_receive(command("ps"), timeout=5.0)
    refusing.join(5)

    assert answer is not None
    assert answer.payload["code"] == 400


def raw_socket(kind: int, address: str | None = None, hwm: int = 1000) -> zmq.Socket:
    """A socket that writes and reads the frames as they are."""
    socket = zmq.Context.instance().socket(kind)
    socket.setsockopt(zmq.LINGER, 0)
    socket.setsockopt(zmq.RCVHWM, hwm)
    socket.setsockopt(zmq.RCVTIMEO, 5000)
    if address is not None:
        socket.connect(address)
    return socket


def test_an_answer_that_cannot_be_read_ends_the_wait():
    peer = raw_socket(zmq.ROUTER)
    address = f"tcp://127.0.0.1:{peer.bind_to_random_port('tcp://127.0.0.1')}"
    client = CommandConnection(address)

    def answer() -> None:
        identity, _ = peer.recv_multipart()
        peer.send_multipart([identity, b"", b"hello"])

    answering = in_thread(answer)
    started = time.monotonic()
    try:
        assert client.send_and_receive(command("ps"), timeout=10.0) is None
        assert time.monotonic() - started < 5.0
    finally:
        answering.join(5)
        client.close()
        peer.close()


def test_the_bytes_of_a_request_and_of_an_answer(server):
    """Clients and orchestrators of other releases read them: they do not change."""
    at = datetime(2026, 12, 29, 8, 30, 15, 123456)
    raw = (
        b'{"sender": "%s", "event_name": "COMMAND", "payload": {"text": "\\u00e8"}, '
        b'"timestamp": "2026-12-29T08:30:15.123456"}'
    )

    peer = raw_socket(zmq.ROUTER)
    port = peer.bind_to_random_port("tcp://127.0.0.1")
    client = CommandConnection(f"tcp://127.0.0.1:{port}")
    client.send_and_receive(ServiceMessage("cli", {"text": "è"}, at), timeout=0)
    _, *request = peer.recv_multipart()
    client.close()
    peer.close()

    peer = raw_socket(zmq.DEALER, server.address)
    peer.send_multipart(request)
    identity, message = server.receive(timeout=5.0)
    server.send_to(identity, ServiceMessage("orch", message.payload, at))
    answer = peer.recv_multipart()
    peer.close()

    assert request == [raw % b"cli"]
    assert answer == [b"", raw % b"orch"]


def test_the_fields_of_a_request_and_of_an_answer():
    request = json.loads(ServiceMessage.create_command("cli", "ps", ["x"]).to_json())
    answer = json.loads(
        ServiceMessage.create_command_response("orchestrator", "success").to_json()
    )

    assert list(request) == list(answer)
    assert list(request) == ["sender", "event_name", "payload", "timestamp"]
    assert list(request["payload"]) == [
        "command",
        "args",
        "request_id",
        "timestamp",
        "meta",
    ]
    assert list(answer["payload"]) == [
        "status",
        "error",
        "reason",
        "error_data",
        "code",
        "data",
        "request_id",
        "timestamp",
        "protocol_version",
    ]


def test_a_transmission_that_is_not_a_message_is_reported_with_its_client(server):
    reported = []
    peer = raw_socket(zmq.DEALER, server.address)
    peer.send(b"hello")
    peer.send_string(command("ps").to_json())

    server.on_malformed = lambda identity, reason: reported.append((identity, reason))
    first, second = server.receive(timeout=5.0), server.receive(timeout=5.0)
    peer.close()

    assert first is None
    identity, request = second
    assert request.payload["command"] == "ps"
    ((client, reason),) = reported
    assert client == identity
    assert "not JSON" in reason


def test_a_transmission_that_is_not_a_message_needs_nobody_to_report_it_to(server):
    peer = raw_socket(zmq.DEALER, server.address)
    peer.send(b"hello")

    assert server.receive(timeout=5.0) is None
    peer.close()


def test_wake_ends_a_receive_in_progress(server):
    returned = threading.Event()

    def receive() -> None:
        server.receive(timeout=30.0)
        returned.set()

    in_thread(receive)
    time.sleep(0.2)
    assert not returned.is_set()

    server.wake()

    assert returned.wait(timeout=5.0)


def test_wakes_before_a_receive_are_not_lost_and_count_as_one(server):
    # More than the buffer of a socket holds: wake() does not block either.
    for _ in range(50_000):
        server.wake()

    started = time.monotonic()
    assert server.receive(timeout=30.0) is None
    assert time.monotonic() - started < 5.0

    started = time.monotonic()
    assert server.receive(timeout=0.3) is None
    assert time.monotonic() - started >= 0.25


def test_wake_does_not_lose_the_message_that_came_with_it(server):
    asking = Asking(server.address, "ps")
    time.sleep(0.2)
    server.wake()

    identity, message = server.receive(timeout=5.0)
    server.send_to(identity, answer_to(message, "done"))

    assert message.payload["command"] == "ps"
    assert asking.text() == "done"


def test_wake_is_safe_while_the_server_closes():
    errors: list[Exception] = []
    for _ in range(20):
        server = CommandServer("tcp://127.0.0.1:*")
        stop = threading.Event()

        def wake() -> None:
            while not stop.is_set():
                try:
                    server.wake()
                except Exception as error:
                    errors.append(error)
                    return

        waking = [in_thread(wake) for _ in range(3)]
        time.sleep(0.002)
        server.close()
        stop.set()
        for thread in waking:
            thread.join(5)
            assert not thread.is_alive()

    assert errors == []


def test_a_closed_server_answers_nobody_and_receives_nothing(server):
    server.close()
    server.close()

    server.wake()
    server.send_to(b"client", command("ps"))
    # An empty answer at once, again and again, would keep a thread busy for nothing.
    with pytest.raises(ValueError, match="closed"):
        server.receive(timeout=5.0)


def test_the_last_answer_leaves_before_the_server_closes(server):
    asking = Asking(server.address, "shutdown")
    identity, request = server.receive(timeout=5.0)
    # More than the buffers of a connection hold: some is left when it closes.
    answer = "bye" * 4_000_000

    server.send_to(identity, answer_to(request, answer))
    server.close()

    assert asking.text() == answer


def test_a_client_that_does_not_read_delays_the_close_by_half_a_second(server):
    peer = raw_socket(zmq.DEALER, server.address, hwm=1)
    peer.send_string(command("ps").to_json())
    identity, request = server.receive(timeout=5.0)
    # More than the buffers of a connection hold, for a client that takes one or two.
    for _ in range(30):
        server.send_to(identity, answer_to(request, "x" * 1_000_000))

    started = time.monotonic()
    closing = in_thread(server.close)
    closing.join(5)
    elapsed = time.monotonic() - started
    peer.close()  # Whatever the server is waiting for, it ends here.
    closing.join(5)

    assert 0.4 <= elapsed < 4


@pytest.mark.parametrize("kind", [CommandServer, CommandConnection])
def test_an_address_that_cannot_be_used_leaves_nothing_open(kind):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(zmq.ZMQError):
            kind("not-a-zmq-address")
        gc.collect()

    assert [str(item.message) for item in caught] == []


def test_two_servers_cannot_share_an_address(server):
    with pytest.raises(zmq.ZMQError, match="in use"):
        CommandServer(server.address)


def _close_the_copies(server: CommandServer, client: CommandConnection) -> None:
    server.close()
    client.close()


@pytest.mark.skipif(
    "fork" not in multiprocessing.get_all_start_methods(), reason="No fork here"
)
def test_a_forked_process_does_not_close_the_channel_of_its_parent(server, client):
    """An agent started with `fork` has copies of what its orchestrator has open."""
    child = multiprocessing.get_context("fork").Process(
        target=_close_the_copies, args=(server, client)
    )
    child.start()
    child.join(10)
    assert child.exitcode == 0

    answering = in_thread(
        lambda: server.send_to(*_answered(server.receive(timeout=5.0)))
    )
    answer = client.send_and_receive(command("ps"), timeout=5.0)
    answering.join(5)

    assert answer is not None and answer.payload["data"] == {"text": "alive"}


def _answered(received: tuple[bytes, ServiceMessage]) -> tuple[bytes, ServiceMessage]:
    identity, request = received
    return identity, answer_to(request, "alive")
