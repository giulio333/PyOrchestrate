"""The lines between the agents and the orchestrator."""

import multiprocessing
import os
import pickle
import selectors
import socket
import struct
from threading import Thread, current_thread
import time
from uuid import uuid4

import pytest

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.orchestrator.channel_handler import ChannelHandler
from PyOrchestrate.core.utilities.agent_line import AgentHub, AgentLink
from PyOrchestrate.core.utilities.messaging import ServiceMessage

METHODS = [
    method
    for method in ("spawn", "fork", "forkserver")
    if method in multiprocessing.get_all_start_methods()
]
BIG = 5_000_000


class Unreadable:
    def __reduce__(self):
        return _refuse, ()


def _refuse():
    raise ValueError("not here")


def message(sender: str, content: object = None) -> ServiceMessage:
    msg = ServiceMessage.create_status(sender, "success")
    msg.payload["content"] = content
    return msg


def call(content: object) -> ServiceMessage:
    msg = message("orchestrator", content)
    msg.payload["capability"] = "any"
    return msg


def new_key() -> AttemptKey:
    return AttemptKey(uuid4(), 1)


def write_numbers(link: AgentLink, sender: str, count: int) -> None:
    for number in range(count):
        link.send(message(sender, number))
    link.close()


def answer_calls(link: AgentLink, sender: str, count: int) -> None:
    calls = link.calls()
    for _ in range(count):
        msg = calls.get()
        assert msg is not None
        link.send(message(sender, msg.payload["content"]))
    link.close()


def write_until_closed(link: AgentLink) -> None:
    content = bytes(10_000)
    try:
        while True:
            link.send(message("a", content))
            time.sleep(0.001)
    except ValueError:
        assert link.closed
    link.close()


def write_and_close(link: AgentLink) -> None:
    link.send(message("a", bytes(BIG)))
    link.close()


def wait_for_a_call(link: AgentLink) -> None:
    assert link.calls().get() is None  # The line closes, and no call comes.


def receive_all(hub: AgentHub, count: int, seconds: float = 20) -> list[ServiceMessage]:
    received: list[ServiceMessage] = []
    deadline = time.monotonic() + seconds
    while len(received) < count and time.monotonic() < deadline:
        msg = hub.receive(timeout=0.1)
        if msg is not None:
            received.append(msg)
    return received


@pytest.fixture
def hub():
    result = AgentHub()
    yield result
    result.close()


@pytest.fixture
def receiving(hub):
    """Have a thread receive all the time, as the message router does."""
    received: list[ServiceMessage] = []
    handler = ChannelHandler(hub, received.append, "Test", poll_timeout=0.05)
    handler.start()
    yield received
    handler.stop()


# From the agents


@pytest.mark.parametrize("method", METHODS)
def test_messages_of_each_process_arrive_whole_and_in_order(hub, method):
    context = multiprocessing.get_context(method)
    senders = ["a", "b", "c"]
    processes = [
        context.Process(target=write_numbers, args=(hub.open(new_key()), name, 500))
        for name in senders
    ]
    for process in processes:
        process.start()

    received = receive_all(hub, 1500)

    for name in senders:
        numbers = [msg.payload["content"] for msg in received if msg.sender == name]
        assert numbers == list(range(500))
    for process in processes:
        process.join(10)
        assert process.exitcode == 0


def test_message_larger_than_the_line_arrives_whole(hub):
    content = os.urandom(3_000_000)
    link = hub.open(new_key())

    link.send(message("a", content))  # Nobody reads yet.

    (received,) = receive_all(hub, 1)
    assert received.payload["content"] == content


def test_half_a_message_does_not_hold_up_the_others(hub):
    key = new_key()
    cut_short, other = hub.open(key), hub.open(new_key())
    cut_short.send(message("cut short", "whole"))
    cut_short.close()
    cut_short._line.sendall(struct.pack("!Q", 1000) + b"half")
    other.send(message("other"))
    hub.open(new_key(), process=False).send(message("thread"))

    received = receive_all(hub, 3)

    assert sorted(msg.sender for msg in received) == ["cut short", "other", "thread"]
    ending = Thread(target=hub.finish, args=(key, 20))
    ending.start()
    assert receive_all(hub, 1, seconds=0.5) == []
    ending.join(5)
    assert not ending.is_alive()
    assert len(hub._lines) == 1


@pytest.mark.parametrize("quiet_process", [True, False])
@pytest.mark.parametrize("chatty_process", [True, False])
def test_agent_that_sends_a_lot_leaves_room_for_the_others(
    hub, chatty_process, quiet_process
):
    chatty = hub.open(new_key(), chatty_process)
    quiet = hub.open(new_key(), quiet_process)
    for number in range(2000):
        chatty.send(message("chatty", number))
    quiet.send(message("quiet"))
    quiet.close()

    received = receive_all(hub, 2001)

    assert [msg.sender for msg in received].index("quiet") < 1000
    numbers = [msg.payload["content"] for msg in received if msg.sender == "chatty"]
    assert numbers == list(range(2000))


def test_what_a_thread_agent_said_does_not_wait_for_a_new_message(hub):
    link = hub.open(new_key(), process=False)
    for number in range(500):
        link.send(message("a", number))
    received = 0
    started = time.monotonic()

    while received < 500:
        received += hub.receive(timeout=5) is not None

    assert time.monotonic() - started < 4


def test_unreadable_message_is_reported_and_the_next_one_arrives(hub):
    errors: list[str] = []
    received: list[str] = []

    class Logger:
        def error(self, text):
            errors.append(text)

        def __getattr__(self, level):
            return lambda text: None

    link = hub.open(new_key())
    link.send(message("a", Unreadable()))
    link.send(message("b"))
    handler = ChannelHandler(
        hub, lambda msg: received.append(msg.sender), "Test", Logger(), 0.05
    )
    handler.start()
    deadline = time.monotonic() + 10
    while not received and time.monotonic() < deadline:
        time.sleep(0.01)
    still_running = handler.is_running()
    handler.stop()

    assert received == ["b"]
    assert len(errors) == 1 and "Unreadable message" in errors[0]
    assert still_running


def test_what_a_thread_agent_sends_is_a_copy(hub):
    link = hub.open(new_key(), process=False)
    content = [1]
    link.send(message("a", content))
    content.append(2)

    received = hub.receive(timeout=1)

    assert received is not None and received.payload["content"] == [1]


@pytest.mark.parametrize("process", [True, False])
def test_what_cannot_be_pickled_is_refused_where_it_is_sent(hub, process):
    link = hub.open(new_key(), process=process)

    with pytest.raises(Exception, match="pickle"):
        link.send(message("a", lambda: None))
    link.send(message("b"))

    assert [msg.sender for msg in receive_all(hub, 1)] == ["b"]


def test_link_of_a_thread_agent_cannot_reach_another_process(hub):
    with pytest.raises(TypeError, match="cannot leave its process"):
        pickle.dumps(hub.open(new_key(), process=False))


# To the agents


@pytest.mark.parametrize("method", METHODS)
def test_each_process_gets_its_own_messages_whole_and_in_order(hub, method):
    context = multiprocessing.get_context(method)
    keys = {name: new_key() for name in ("a", "b", "c")}
    processes = [
        context.Process(target=answer_calls, args=(hub.open(key), name, 500))
        for name, key in keys.items()
    ]
    for process in processes:
        process.start()
    for number in range(500):
        for name, key in keys.items():
            hub.tell(key, call(f"{name}{number}"))

    received = receive_all(hub, 1500)

    for name in keys:
        contents = [msg.payload["content"] for msg in received if msg.sender == name]
        assert contents == [f"{name}{number}" for number in range(500)]
    for process in processes:
        process.join(10)
        assert process.exitcode == 0


def test_tell_does_not_wait_and_keeps_the_order_of_what_has_no_room(hub, receiving):
    key = new_key()
    link = hub.open(key)
    contents: list[object] = [bytes(BIG), "small", bytes(BIG)]
    contents += [f"after {number}" for number in range(100)]
    started = time.monotonic()
    for content in contents:
        hub.tell(key, call(content))
    took = time.monotonic() - started

    calls = link.calls()  # Only now somebody reads.
    arrived = [calls.get(timeout=20) for _ in contents]

    assert [msg.payload["content"] for msg in arrived if msg] == contents
    assert took < 2
    # Nothing is left to write: waiting for room would only burn the processor.
    deadline = time.monotonic() + 5
    while hub._selector.get_key(hub._lines[key].ours).events != selectors.EVENT_READ:
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_many_threads_can_speak_to_the_same_agent(hub, receiving):
    key = new_key()
    link = hub.open(key)

    def tell(sender: int) -> None:
        for number in range(50):
            hub.tell(key, call((sender, number, bytes(20_000))))

    threads = [Thread(target=tell, args=(sender,)) for sender in range(4)]
    for thread in threads:
        thread.start()
    calls = link.calls()
    arrived = [calls.get(timeout=20) for _ in range(200)]

    told = [msg.payload["content"] for msg in arrived if msg]
    for sender in range(4):
        numbers = [number for who, number, _ in told if who == sender]
        assert numbers == list(range(50))
    assert all(content == bytes(20_000) for _, _, content in told)


def test_agent_that_does_not_read_holds_up_only_itself(hub, receiving):
    stuck, free = new_key(), new_key()
    links = hub.open(stuck), hub.open(free)
    for _ in range(3):
        hub.tell(stuck, call(bytes(BIG)))

    calls = links[1].calls()
    started = time.monotonic()
    for number in range(200):
        hub.tell(free, call(number))
        links[1].send(message("free", number))
        answer = calls.get(timeout=5)
        assert answer is not None and answer.payload["content"] == number
    assert time.monotonic() - started < 5

    deadline = time.monotonic() + 5
    while len(receiving) < 200 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert [msg.payload["content"] for msg in receiving] == list(range(200))


def test_requests_and_answers_go_to_who_waits_for_them(hub):
    for process in (True, False):
        key = new_key()
        link = hub.open(key, process=process)
        answers: list[object] = []
        calls = link.calls()
        link.on_reply(lambda msg: answers.append(msg and msg.payload["content"]))

        hub.tell(key, message("orchestrator", "answer"))
        hub.tell(key, call("request"))

        request = calls.get(timeout=5)  # Behind the answer.
        assert request is not None and request.payload["content"] == "request"
        assert answers == ["answer"]


def test_answer_to_a_thread_agent_needs_no_thread_to_carry_it(hub):
    key = new_key()
    link = hub.open(key, process=False)
    carriers: list[Thread] = []
    link.on_reply(lambda msg: carriers.append(current_thread()))

    hub.tell(key, message("orchestrator"))

    assert carriers == [current_thread()]


def test_unreadable_message_does_not_end_the_reading_of_the_agent(hub, capfd):
    key = new_key()
    link = hub.open(key)
    calls = link.calls()

    hub.tell(key, call(Unreadable()))
    hub.tell(key, call("next"))

    msg = calls.get(timeout=5)
    assert msg is not None and msg.payload["content"] == "next"
    assert "not here" in capfd.readouterr().err


def test_default_timeout_of_the_sockets_does_not_close_a_line(hub):
    key = new_key()
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(0.05)
    try:
        calls = hub.open(key).calls()
    finally:
        socket.setdefaulttimeout(previous)
    time.sleep(0.2)

    hub.tell(key, call("late"))

    msg = calls.get(timeout=5)
    assert msg is not None and msg.payload["content"] == "late"


def test_line_made_of_tcp_works_too(monkeypatch):
    """Windows has no other kind."""

    def tcp_pair():
        with socket.create_server(("127.0.0.1", 0)) as server:
            one = socket.create_connection(server.getsockname())
            other, _ = server.accept()
            return one, other

    monkeypatch.setattr(socket, "socketpair", tcp_pair)
    hub = AgentHub()
    handler = ChannelHandler(hub, lambda msg: None, "Test", poll_timeout=0.05)
    handler.start()
    try:
        key = new_key()
        link = hub.open(key)
        nodelay = link._line.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
        calls = link.calls()
        for content in (bytes(BIG), "small"):
            hub.tell(key, call(content))
            msg = calls.get(timeout=20)
            assert msg is not None and msg.payload["content"] == content
        assert nodelay
    finally:
        handler.stop()
        hub.close()


# The end


@pytest.mark.parametrize("process", [True, False])
def test_finish_waits_until_the_last_messages_are_handled(hub, process):
    handled: list[int] = []

    def handle(msg: ServiceMessage) -> None:
        time.sleep(0.02)
        handled.append(msg.payload["content"][0])

    key = new_key()
    link = hub.open(key, process=process)
    for number in range(10):
        # Together, more than what is read from a line at once.
        link.send(message("a", (number, bytes(20_000))))
    handler = ChannelHandler(hub, handle, "Test", poll_timeout=0.05)
    handler.start()
    link.close()

    hub.finish(key, timeout=20)

    assert handled == list(range(10))
    assert not hub._lines and not hub._threads
    handler.stop()


@pytest.mark.parametrize("process", [True, False])
def test_everyone_who_waits_for_an_end_is_told(hub, process):
    key = new_key()
    hub.open(key, process)
    waiting = [Thread(target=hub.finish, args=(key, 20)) for _ in range(3)]
    for thread in waiting:
        thread.start()
    time.sleep(0.1)

    assert receive_all(hub, 1, seconds=0.5) == []

    for thread in waiting:
        thread.join(5)
        assert not thread.is_alive()


def test_finish_does_not_wait_for_a_reader_that_is_gone(hub):
    key = new_key()
    hub.open(key)
    started = time.monotonic()

    hub.finish(key, timeout=0.2)
    hub.close()
    hub.finish(key, timeout=20)

    assert time.monotonic() - started < 5


@pytest.mark.parametrize("process", [True, False])
def test_nothing_reaches_an_attempt_that_has_ended(hub, receiving, process):
    ended, next_one = new_key(), new_key()
    link = hub.open(ended, process=process)
    hub.tell(ended, call("never read"))

    hub.finish(ended, timeout=5)
    with pytest.raises(ValueError):
        hub.tell(ended, call("too late"))
    calls = hub.open(next_one, process=process).calls()
    hub.tell(next_one, call("for the next one"))

    msg = calls.get(timeout=5)
    assert msg is not None and msg.payload["content"] == "for the next one"
    assert calls.empty()
    assert link is not None


def test_nothing_can_be_sent_once_closed(hub):
    keys = new_key(), new_key()
    links = hub.open(keys[0]), hub.open(keys[1], process=False)
    links[0].close()
    hub.close()

    assert hub.closed
    for key, link in zip(keys, links):
        assert link.closed
        with pytest.raises(ValueError):
            link.send(message("a"))
        with pytest.raises(ValueError):
            hub.tell(key, call("a"))
    with pytest.raises(ValueError):
        hub.receive(timeout=0)
    with pytest.raises(ValueError):
        hub.open(new_key())


def test_close_ends_the_wait_of_who_receives(hub):
    refused: list[bool] = []

    def receive():
        try:
            while True:
                hub.receive(timeout=None)
        except ValueError:
            refused.append(True)

    thread = Thread(target=receive)
    thread.start()
    time.sleep(0.1)

    hub.close()

    thread.join(5)
    assert refused == [True]


@pytest.mark.parametrize("method", METHODS)
def test_line_nobody_reads_any_more_does_not_hold_the_agent(method):
    context = multiprocessing.get_context(method)
    hub = AgentHub()
    processes = [
        context.Process(target=agent, args=(hub.open(new_key()),))
        for agent in (write_until_closed, write_and_close, wait_for_a_call)
    ]
    for process in processes:
        process.start()
    try:
        assert receive_all(hub, 1)
        hub.close()
        for process in processes:
            process.join(20)
            assert process.exitcode == 0
    finally:
        for process in processes:
            process.kill()


def test_broken_line_stops_nobody_else(hub):
    key = new_key()
    broken, other = hub.open(key), hub.open(new_key())
    broken._line.shutdown(socket.SHUT_WR)
    broken._line.close()
    other.send(message("other"))

    assert [msg.sender for msg in receive_all(hub, 1)] == ["other"]
    with pytest.raises(ValueError):
        hub.tell(key, call("anyone there?"))
    started = time.monotonic()
    assert hub.receive(timeout=0.3) is None
    assert time.monotonic() - started > 0.2  # It does not spin on it.
    ending = Thread(target=hub.finish, args=(key, 20))
    ending.start()
    receive_all(hub, 1, seconds=0.5)
    ending.join(5)
    assert not ending.is_alive()


def test_link_without_an_orchestrator_drops_what_is_sent():
    link = pickle.loads(pickle.dumps(AgentLink()))

    link.send(message("a"))
    link.close()

    assert not link.connected
    assert link.closed
