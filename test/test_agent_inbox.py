"""The pipes between the process agents and the orchestrator."""

import multiprocessing
import os
import struct
from threading import Thread
import time
from uuid import uuid4

import pytest

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.orchestrator.channel_handler import ChannelHandler
from PyOrchestrate.core.utilities.agent_inbox import AgentInbox
from PyOrchestrate.core.utilities.messaging import ServiceMessage

METHODS = [
    method
    for method in ("spawn", "fork")
    if method in multiprocessing.get_all_start_methods()
]


class Unreadable:
    def __reduce__(self):
        return _refuse, ()


def _refuse():
    raise ValueError("not here")


def message(sender: str, content: object = None) -> ServiceMessage:
    msg = ServiceMessage.create_status(sender, "success")
    msg.payload["content"] = content
    return msg


def new_key() -> AttemptKey:
    return AttemptKey(uuid4(), 1)


def write_numbers(pipe, sender: str, count: int) -> None:
    for number in range(count):
        pipe.send("orchestrator", message(sender, number))
    pipe.close()


def receive_all(inbox: AgentInbox, count: int, seconds: float = 20) -> list:
    received: list[ServiceMessage] = []
    deadline = time.monotonic() + seconds
    while len(received) < count and time.monotonic() < deadline:
        msg = inbox.receive(timeout=0.1)
        if msg is not None:
            received.append(msg)
    return received


@pytest.fixture
def inbox():
    result = AgentInbox()
    yield result
    result.close()


@pytest.mark.parametrize("method", METHODS)
def test_messages_of_each_process_arrive_whole_and_in_order(inbox, method):
    context = multiprocessing.get_context(method)
    senders = ["a", "b", "c"]
    processes = [
        context.Process(target=write_numbers, args=(inbox.open(new_key()), name, 500))
        for name in senders
    ]
    for process in processes:
        process.start()

    received = receive_all(inbox, 1500)

    for name in senders:
        numbers = [msg.payload["content"] for msg in received if msg.sender == name]
        assert numbers == list(range(500))
    for process in processes:
        process.join(10)
        assert process.exitcode == 0


def test_message_larger_than_the_pipe_arrives_whole(inbox):
    content = os.urandom(3_000_000)
    pipe = inbox.open(new_key())

    pipe.send("orchestrator", message("a", content))  # Nobody reads yet.

    (received,) = receive_all(inbox, 1)
    assert received.payload["content"] == content


def test_half_a_message_does_not_hold_up_the_others(inbox):
    key = new_key()
    cut_short, other = inbox.open(key), inbox.open(new_key())
    cut_short.send("orchestrator", message("cut short", "whole"))
    cut_short.close()
    os.write(cut_short._connection.fileno(), struct.pack("!Q", 1000) + b"half")
    other.send("orchestrator", message("other"))
    inbox.send("orchestrator", message("thread"))

    received = receive_all(inbox, 3)

    assert sorted(msg.sender for msg in received) == ["cut short", "other", "thread"]
    ending = Thread(target=inbox.finish, args=(key, 20))
    ending.start()
    assert receive_all(inbox, 1, seconds=0.5) == []
    ending.join(5)
    assert not ending.is_alive()
    assert len(inbox._pipes) == 1


def test_agent_that_sends_a_lot_leaves_room_for_the_others(inbox):
    pipe = inbox.open(new_key())
    for number in range(100):
        inbox.send("orchestrator", message("thread", number))
    assert receive_all(inbox, 1)
    pipe.send("orchestrator", message("process"))
    pipe.close()
    for number in range(100):
        inbox.send("orchestrator", message("thread", number))

    senders = [msg.sender for msg in receive_all(inbox, 200)]

    assert senders.index("process") == 99  # Before the second hundred.
    assert senders.count("thread") == 199


def test_unreadable_message_is_reported_and_the_next_one_arrives(inbox):
    errors: list[str] = []
    received: list[str] = []

    class Logger:
        def error(self, text):
            errors.append(text)

        def __getattr__(self, level):
            return lambda text: None

    pipe = inbox.open(new_key())
    pipe.send("orchestrator", message("a", Unreadable()))
    pipe.send("orchestrator", message("b"))
    handler = ChannelHandler(
        inbox, lambda msg: received.append(msg.sender), "Test", Logger(), 0.05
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


@pytest.mark.parametrize("own_process", [True, False])
def test_finish_waits_until_the_last_messages_are_handled(inbox, own_process):
    handled: list[int] = []

    def handle(msg: ServiceMessage) -> None:
        time.sleep(0.02)
        handled.append(msg.payload["content"])

    key = new_key()
    channel = inbox.open(key) if own_process else inbox
    for number in range(10):
        channel.send("orchestrator", message("a", number))
    if own_process:
        channel.close()
    handler = ChannelHandler(inbox, handle, "Test", poll_timeout=0.05)
    handler.start()

    inbox.finish(key, timeout=20)

    assert handled == list(range(10))
    assert not inbox._pipes
    handler.stop()


def test_finish_does_not_wait_for_a_reader_that_is_gone(inbox):
    key = new_key()
    inbox.open(key)
    started = time.monotonic()

    inbox.finish(key, timeout=0.2)
    inbox.close()
    inbox.finish(key, timeout=20)

    assert time.monotonic() - started < 5


def test_what_is_sent_is_a_copy(inbox):
    content = [1]
    inbox.send("orchestrator", message("a", content))
    content.append(2)

    received = inbox.receive(timeout=1)

    assert received is not None and received.payload["content"] == [1]


def test_nothing_can_be_sent_once_closed(inbox):
    pipe = inbox.open(new_key())
    pipe.close()
    inbox.close()

    for channel in (pipe, inbox):
        assert channel.closed
        with pytest.raises(ValueError):
            channel.send("orchestrator", message("a"))
    with pytest.raises(ValueError):
        inbox.receive(timeout=0)
    with pytest.raises(ValueError):
        inbox.open(new_key())


def test_pipe_nobody_reads_any_more_does_not_hold_the_agent():
    context = multiprocessing.get_context("spawn")
    inbox = AgentInbox()
    pipe = inbox.open(new_key())
    process = context.Process(target=write_numbers, args=(pipe, "a", 5000))
    process.start()
    try:
        assert receive_all(inbox, 1)
        inbox.close()
        process.join(20)
        assert not process.is_alive()
    finally:
        process.kill()
