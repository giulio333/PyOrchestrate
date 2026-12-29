"""The lines between the agents and the orchestrator."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import errno
import multiprocessing
import os
import pickle
import selectors
import socket
import struct
from queue import SimpleQueue
from threading import Event, Thread, current_thread
import time
from uuid import uuid4

from loguru import logger
import pytest

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.messages import CapabilityCall, CapabilityResult, ServiceReply
from PyOrchestrate.core.orchestrator.channel_handler import ChannelHandler
from PyOrchestrate.core.utilities import agent_line
from PyOrchestrate.core.utilities.agent_line import AgentHub, AgentLink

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


Received = tuple[AttemptKey, CapabilityResult]
"""What the hub returns for a `message`."""


def message(content: object = None) -> CapabilityResult:
    return CapabilityResult("any", content)


def call(content: object) -> CapabilityCall:
    return CapabilityCall("any", "any", {"content": content}, 0.0)


def contents_of(received: list[Received], key: AttemptKey | None = None) -> list:
    """Return what was received, from anyone or from one attempt."""
    return [msg.result for sender, msg in received if key in (None, sender)]


def new_key() -> AttemptKey:
    return AttemptKey(uuid4(), 1)


def write_numbers(link: AgentLink, count: int) -> None:
    for number in range(count):
        link.send(message(number))
    link.close()


def answer_calls(link: AgentLink, count: int) -> None:
    calls = link.calls()
    for _ in range(count):
        msg = calls.get()
        assert msg is not None
        link.send(message(msg.args["content"]))
    link.close()


def write_until_closed(link: AgentLink) -> None:
    content = bytes(10_000)
    try:
        while True:
            link.send(message(content))
            time.sleep(0.001)
    except ValueError:
        assert link.closed
    link.close()


def write_and_close(link: AgentLink) -> None:
    link.send(message(bytes(BIG)))
    link.close()


def wait_for_a_call(link: AgentLink) -> None:
    assert link.calls().get() is None  # The line closes, and no call comes.


def receive_all(hub: AgentHub, count: int, seconds: float = 20) -> list[Received]:
    received: list[Received] = []
    deadline = time.monotonic() + seconds
    while len(received) < count and time.monotonic() < deadline:
        msg = hub.receive(timeout=0.1)
        if msg is not None:
            received.append(msg)
    return received


def wait_until(condition: Callable[[], object], seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def turns_in(hub: AgentHub, seconds: float) -> int:
    """Count how often the thread that receives wakes up, with nothing to do."""
    turns = 0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        assert hub.receive(timeout=0.1) is None
        turns += 1
    return turns


class FailingSocket:
    """A socket whose first sends, or all of them, fail with an error of the system."""

    def __init__(self, line: socket.socket, code: int, times: float) -> None:
        self._line = line
        self._code = code
        self.times = times
        self.tried = 0

    def send(self, data: bytes) -> int:
        self.tried += 1
        if self.tried <= self.times:
            raise OSError(self._code, os.strerror(self._code))
        return self._line.send(data)

    def __getattr__(self, name: str) -> object:
        return getattr(self._line, name)


def make_sends_fail(hub: AgentHub, key: AttemptKey, code: int, times: float):
    line = hub._lines[key]
    failing = FailingSocket(line.ours, code, times)
    line.ours = failing  # type: ignore[assignment]
    return failing


@pytest.fixture
def hub():
    result = AgentHub()
    yield result
    result.close()


@pytest.fixture
def receiving(hub):
    """Have a thread receive all the time, as the message router does."""
    received: list[Received] = []
    handler = ChannelHandler(hub, received.append, "Test", poll_timeout=0.05)
    handler.start()
    yield received
    handler.stop()


# From the agents


@pytest.mark.parametrize("method", METHODS)
def test_messages_of_each_process_arrive_whole_and_in_order(hub, method):
    context = multiprocessing.get_context(method)
    keys = [new_key() for _ in range(3)]
    processes = [
        context.Process(target=write_numbers, args=(hub.open(key), 500)) for key in keys
    ]
    for process in processes:
        process.start()

    received = receive_all(hub, 1500)

    for key in keys:
        assert contents_of(received, key) == list(range(500))
    for process in processes:
        process.join(10)
        assert process.exitcode == 0


def test_message_larger_than_the_line_arrives_whole(hub):
    content = os.urandom(3_000_000)
    link = hub.open(new_key())

    link.send(message(content))  # Nobody reads yet.

    assert contents_of(receive_all(hub, 1)) == [content]


def test_half_a_message_does_not_hold_up_the_others(hub):
    key = new_key()
    cut_short, other = hub.open(key), hub.open(new_key())
    cut_short.send(message("cut short"))
    cut_short.close()
    cut_short._line.sendall(struct.pack("!Q", 1000) + b"half")
    other.send(message("other"))
    hub.open(new_key(), process=False).send(message("thread"))

    received = receive_all(hub, 3)

    assert sorted(contents_of(received)) == ["cut short", "other", "thread"]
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
    chatty_key, quiet_key = new_key(), new_key()
    chatty = hub.open(chatty_key, chatty_process)
    quiet = hub.open(quiet_key, quiet_process)
    padding = bytes(1000)
    one_turn = agent_line._TURN_MESSAGES
    if chatty_process:
        shortest = len(agent_line._frame(message((0, padding))))
        one_turn = agent_line._TURN_SIZE // shortest + 1
    for number in range(2000):
        chatty.send(message((number, padding)))
    quiet.send(message())
    quiet.close()
    time.sleep(0.2)  # Let the line of a chatty process fill up.

    received = receive_all(hub, 2001)

    # Both had something to say from the first turn.
    assert [key for key, _ in received].index(quiet_key) <= one_turn
    numbers = [number for number, _ in contents_of(received, chatty_key)]
    assert numbers == list(range(2000))


def test_what_a_thread_agent_said_does_not_wait_for_a_new_message(hub):
    link = hub.open(new_key(), process=False)
    for number in range(500):
        link.send(message(number))
    received = 0
    started = time.monotonic()

    while received < 500:
        received += hub.receive(timeout=5) is not None

    assert time.monotonic() - started < 4


@pytest.mark.parametrize("process", [True, False])
def test_message_comes_with_the_attempt_that_sent_it(hub, process):
    keys = new_key(), new_key()
    links = [hub.open(key, process) for key in keys]

    links[1].send(message("second"))
    second = receive_all(hub, 1)
    links[0].send(message("first"))

    assert second == [(keys[1], message("second"))]
    assert receive_all(hub, 1) == [(keys[0], message("first"))]


def test_unreadable_message_is_reported_and_the_next_one_arrives(hub):
    errors: list[str] = []
    received: list[str] = []

    class Logger:
        def error(self, text):
            errors.append(text)

        def __getattr__(self, level):
            return lambda text: None

    link = hub.open(new_key())
    link.send(message(Unreadable()))
    link.send(message("b"))
    handler = ChannelHandler(
        hub, lambda item: received.append(item[1].result), "Test", Logger(), 0.05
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
    link.send(message(content))
    content.append(2)

    received = hub.receive(timeout=1)

    assert received is not None and received[1].result == [1]


@pytest.mark.parametrize("process", [True, False])
def test_what_cannot_be_pickled_is_refused_where_it_is_sent(hub, process):
    link = hub.open(new_key(), process=process)

    with pytest.raises(Exception, match="pickle"):
        link.send(message(lambda: None))
    link.send(message("b"))

    assert contents_of(receive_all(hub, 1)) == ["b"]


def test_link_of_a_thread_agent_cannot_reach_another_process(hub):
    with pytest.raises(TypeError, match="cannot leave its process"):
        pickle.dumps(hub.open(new_key(), process=False))


# To the agents


@pytest.mark.parametrize("method", METHODS)
def test_each_process_gets_its_own_messages_whole_and_in_order(hub, method):
    context = multiprocessing.get_context(method)
    keys = {name: new_key() for name in ("a", "b", "c")}
    processes = [
        context.Process(target=answer_calls, args=(hub.open(key), 500))
        for key in keys.values()
    ]
    for process in processes:
        process.start()
    for number in range(500):
        for name, key in keys.items():
            hub.tell(key, call(f"{name}{number}"))

    received = receive_all(hub, 1500)

    for name, key in keys.items():
        told = [f"{name}{number}" for number in range(500)]
        assert contents_of(received, key) == told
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

    assert [msg.args["content"] for msg in arrived if msg] == contents
    assert took < 2
    # Nothing is left to write: waiting for room would only burn the processor.
    line = hub._lines[key].ours

    def only_read() -> bool:
        # On macOS a line is out of the selector for a moment while that changes.
        watched = hub._selector.get_map().get(line)
        return watched is not None and watched.events == selectors.EVENT_READ

    wait_until(only_read)


def test_what_has_no_room_wakes_up_who_receives(hub):
    # The next poll is far away: only a wake-up can make it write the rest in time.
    handler = ChannelHandler(hub, print, "Test", poll_timeout=30)
    key = new_key()
    link = hub.open(key)
    handler.start()
    time.sleep(0.2)

    hub.tell(key, call(bytes(BIG)))

    msg = link.calls().get(timeout=10)
    assert msg is not None and len(msg.args["content"]) == BIG
    hub.close()
    handler.stop()


@pytest.mark.parametrize("code, times", [(errno.ENOBUFS, 5), (errno.EIO, 1)])
def test_send_that_fails_for_a_moment_loses_nothing(hub, receiving, code, times):
    key = new_key()
    calls = hub.open(key).calls()
    make_sends_fail(hub, key, code, times)

    for number in range(5):
        hub.tell(key, call(number))

    arrived = [calls.get(timeout=5) for _ in range(5)]
    assert [msg.args["content"] for msg in arrived if msg] == list(range(5))
    wait_until(lambda: not hub._lines[key]._unwritten)


def test_system_without_memory_for_a_line_does_not_burn_the_processor(hub):
    key, other = new_key(), new_key()
    calls, others = hub.open(key).calls(), hub.open(other).calls()
    failing = make_sends_fail(hub, key, errno.ENOBUFS, times=float("inf"))
    hub.tell(key, call("late"))

    turns = turns_in(hub, seconds=1)
    hub.tell(other, call("in time"))

    assert 2 < failing.tried < 250 and turns < 250
    msg = others.get(timeout=5)
    assert msg is not None and msg.args["content"] == "in time"
    failing.times = 0
    turns_in(hub, seconds=0.2)
    msg = calls.get(timeout=5)
    assert msg is not None and msg.args["content"] == "late"
    assert turns_in(hub, seconds=0.5) <= 6  # It sleeps again.


def test_line_that_cannot_be_written_any_more_is_closed(hub, receiving):
    key, other = new_key(), new_key()
    calls, others = hub.open(key).calls(), hub.open(other).calls()
    make_sends_fail(hub, key, errno.EIO, times=float("inf"))

    hub.tell(key, call("lost"))

    assert calls.get(timeout=5) is None
    with pytest.raises(ValueError):
        hub.tell(key, call("too late"))
    hub.tell(other, call("in time"))
    msg = others.get(timeout=5)
    assert msg is not None and msg.args["content"] == "in time"


def test_agent_waits_when_the_system_has_no_memory_for_its_line(hub):
    link = hub.open(new_key())
    link._line = FailingSocket(  # type: ignore[attr-defined]
        link._line, errno.ENOBUFS, times=3  # type: ignore[attr-defined]
    )

    link.send(message(bytes(BIG)))
    link.send(message("b"))

    assert contents_of(receive_all(hub, 2)) == [bytes(BIG), "b"]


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

    told = [msg.args["content"] for msg in arrived if msg]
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
        links[1].send(message(number))
        answer = calls.get(timeout=5)
        assert answer is not None and answer.args["content"] == number
    assert time.monotonic() - started < 5

    deadline = time.monotonic() + 5
    while len(receiving) < 200 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert contents_of(receiving) == list(range(200))


def test_requests_and_answers_go_to_who_waits_for_them(hub):
    for process in (True, False):
        key = new_key()
        link = hub.open(key, process=process)
        answers: list[object] = []
        calls = link.calls()
        link.on_reply(lambda reply: answers.append(reply and reply.result))

        hub.tell(key, ServiceReply("any", "answer"))
        hub.tell(key, call("request"))

        request = calls.get(timeout=5)  # Behind the answer.
        assert request is not None and request.args["content"] == "request"
        assert answers == ["answer"]


def test_answer_to_a_thread_agent_needs_no_thread_to_carry_it(hub):
    key = new_key()
    link = hub.open(key, process=False)
    carriers: list[Thread] = []
    link.on_reply(lambda msg: carriers.append(current_thread()))

    hub.tell(key, ServiceReply("any"))

    assert carriers == [current_thread()]


def test_unreadable_message_does_not_end_the_reading_of_the_agent(hub, capfd):
    key = new_key()
    link = hub.open(key)
    calls = link.calls()

    hub.tell(key, call(Unreadable()))
    hub.tell(key, call("next"))

    msg = calls.get(timeout=5)
    assert msg is not None and msg.args["content"] == "next"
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
    assert msg is not None and msg.args["content"] == "late"


def test_line_made_of_tcp_works_too(monkeypatch):
    """Windows has no other kind."""

    def tcp_pair():
        with socket.create_server(("127.0.0.1", 0)) as server:
            one = socket.create_connection(server.getsockname())
            other, _ = server.accept()
            return one, other

    monkeypatch.setattr(socket, "socketpair", tcp_pair)
    hub = AgentHub()
    handler = ChannelHandler(hub, lambda received: None, "Test", poll_timeout=0.05)
    handler.start()
    try:
        key = new_key()
        link = hub.open(key)
        nodelay = link._line.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
        calls = link.calls()
        for content in (bytes(BIG), "small"):
            hub.tell(key, call(content))
            msg = calls.get(timeout=20)
            assert msg is not None and msg.args["content"] == content
        assert nodelay
    finally:
        handler.stop()
        hub.close()


# The end


@pytest.mark.parametrize("process", [True, False])
def test_finish_waits_until_the_last_messages_are_handled(hub, process):
    handled: list[int] = []

    def handle(received: Received) -> None:
        time.sleep(0.02)
        handled.append(received[1].result[0])

    key = new_key()
    link = hub.open(key, process=process)
    for number in range(10):
        # Together, more than what is read from a line at once.
        link.send(message((number, bytes(20_000))))
    handler = ChannelHandler(hub, handle, "Test", poll_timeout=0.05)
    handler.start()
    link.close()

    hub.finish(key, timeout=20)

    assert handled == list(range(10))
    assert not hub._lines and not hub._threads
    handler.stop()


@pytest.mark.parametrize("process", [True, False])
def test_finish_waits_again_after_its_time_ran_out(hub, process):
    handled: list[int] = []

    def handle(received: Received) -> None:
        time.sleep(0.2)
        handled.append(received[1].result)

    key = new_key()
    link = hub.open(key, process=process)
    for number in range(5):
        link.send(message(number))
    link.close()
    handler = ChannelHandler(hub, handle, "Test", poll_timeout=0.05)
    handler.start()

    hub.finish(key, timeout=0.3)
    assert len(handled) < 5
    hub.finish(key, timeout=20)

    assert handled == list(range(5))
    handler.stop()


@pytest.mark.parametrize("process", [True, False])
def test_nothing_is_kept_for_an_attempt_that_has_ended(hub, process):
    key = new_key()
    link = hub.open(key, process=process)
    link.send(message("a"))
    link.close()

    hub.finish(key, timeout=0)  # Nobody receives yet.
    assert contents_of(receive_all(hub, 1)) == ["a"]
    assert receive_all(hub, 1, seconds=0.3) == []

    kept = hub._lines, hub._threads, hub._local, hub._ending, hub._changed
    assert not any(kept)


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


def test_what_an_agent_has_not_read_holds_up_neither_its_end_nor_the_close(
    hub, receiving
):
    ended, running = new_key(), new_key()
    links = hub.open(ended), hub.open(running)
    for key in (ended, running) * 3:
        hub.tell(key, call(bytes(BIG)))
    started = time.monotonic()

    hub.finish(ended, timeout=20)
    hub.close()

    assert time.monotonic() - started < 5
    assert len(links) == 2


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
    assert msg is not None and msg.args["content"] == "for the next one"
    assert calls.empty()
    assert link is not None


def test_line_of_an_ended_agent_leaves_the_processor_alone(hub, receiving):
    key = new_key()
    hub.open(key)
    # As an agent started with a fork holds, for as long as it runs.
    copy = hub._lines[key].ours.dup()

    hub.finish(key, timeout=5)

    with copy:
        started = time.process_time()
        time.sleep(1)
        assert time.process_time() - started < 0.3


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


class SlowlyClosed:
    """A socket that takes a while to close, as if its thread lost its turn there."""

    def __init__(self, line: socket.socket, pause: Callable[[], None]) -> None:
        self._line = line
        self._pause = pause

    def fileno(self) -> int:
        return self._line.fileno()

    def close(self) -> None:
        file = self._line.detach()
        self._pause()
        os.close(file)


@pytest.mark.skipif("fork" not in METHODS, reason="it takes a fork")
@pytest.mark.parametrize("moment", ["while it opens", "while open", "while it closes"])
def test_process_forked_at_any_moment_keeps_no_line_open(monkeypatch, moment):
    now = Event()
    agent_ends: SimpleQueue[socket.socket] = SimpleQueue()
    make_pair = socket.socketpair

    def pause() -> None:
        now.set()
        time.sleep(0.3)

    def make_pair_slowly():
        pair = make_pair()
        pause()
        return pair

    def open_and_close() -> None:
        line = agent_line._Line(new_key())
        agent_ends.put(line.theirs.dup())
        if moment == "while open":
            pause()
        elif moment == "while it closes":
            line.ours = SlowlyClosed(line.ours, pause)  # type: ignore[assignment]
        line.close()

    if moment == "while it opens":
        monkeypatch.setattr(socket, "socketpair", make_pair_slowly)
    thread = Thread(target=open_and_close)
    # Another agent, or anything else that the program forks.
    process = multiprocessing.get_context("fork").Process(target=time.sleep, args=(60,))
    thread.start()
    assert now.wait(10)
    process.start()
    try:
        thread.join(10)
        with agent_ends.get(timeout=10) as agent_end:
            agent_end.settimeout(5)
            assert agent_end.recv(1) == b""
        assert process.is_alive()
    finally:
        process.kill()
        process.join()


def do_nothing() -> None:
    pass


def ends_soon(action: Callable[[], object]) -> bool:
    """Do something in a thread of its own, and tell whether it does not get stuck."""
    thread = Thread(target=action, daemon=True)
    thread.start()
    thread.join(5)
    return not thread.is_alive()


@contextmanager
def a_fork_waits(sink: Callable[[], object] = do_nothing) -> Iterator[None]:
    """Have a thread wait to fork, as loguru makes it do, until a log sink is done.

    Args:
        sink: What the sink does before that, at the end of the context.
    """
    writing, end = Event(), Event()

    def write(line: str) -> None:
        writing.set()
        end.wait(60)
        sink()

    number = logger.add(write, filter=lambda record: "slow sink" in record["extra"])
    slow = logger.bind(**{"slow sink": True})
    process = multiprocessing.get_context("fork").Process(target=do_nothing)
    threads = [Thread(target=slow.info, args=("A line",)), Thread(target=process.start)]
    try:
        threads[0].start()
        assert writing.wait(10)
        threads[1].start()
        wait_until(agent_line._our_ends_lock.locked)
        yield
    finally:
        end.set()
        for thread in threads:
            thread.join(30)
        logger.remove(number)
    # Not with join(): another thread that starts a process may collect the exit code.
    wait_until(lambda: process.exitcode is not None)
    assert process.exitcode == 0


@pytest.mark.skipif("fork" not in METHODS, reason="it takes a fork")
def test_log_sink_can_speak_while_one_agent_is_forked_and_another_opens(hub):
    talker = hub.open(new_key(), process=False)
    spoke = []

    def speak() -> None:
        spoke.append(ends_soon(lambda: talker.send(message("from a sink"))))

    opening = Thread(target=hub.open, args=(new_key(),))
    with a_fork_waits(speak):
        opening.start()
        time.sleep(0.2)  # Now it waits for the fork.

    opening.join(10)
    assert not opening.is_alive()
    assert spoke == [True]
    assert len(receive_all(hub, 1)) == 1


@pytest.mark.skipif("fork" not in METHODS, reason="it takes a fork")
def test_fork_that_waits_stops_neither_the_receiver_nor_who_sends(hub, receiving):
    ended = new_key()
    hub.open(ended)
    talker = hub.open(new_key(), process=False)

    with a_fork_waits():
        assert ends_soon(lambda: hub.finish(ended, timeout=60))
        assert ends_soon(lambda: talker.send(message()))
        wait_until(lambda: receiving)
        assert ends_soon(hub.close)


def test_broken_line_stops_nobody_else(hub):
    key = new_key()
    broken, other = hub.open(key), hub.open(new_key())
    broken._line.shutdown(socket.SHUT_WR)
    broken._line.close()
    other.send(message("other"))

    assert contents_of(receive_all(hub, 1)) == ["other"]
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


@pytest.mark.parametrize("process", [True, False])
def test_who_waits_is_told_that_the_line_has_closed(hub, process):
    link = hub.open(new_key(), process)
    replies: SimpleQueue[ServiceReply | None] = SimpleQueue()
    calls = link.calls()
    link.on_reply(replies.put)

    hub.close()

    assert calls.get(timeout=5) is None
    assert replies.get(timeout=5) is None
    assert link.closed


# What only some systems do


def test_agents_beyond_what_the_system_can_watch_are_refused(monkeypatch):
    monkeypatch.setattr(selectors, "DefaultSelector", selectors.SelectSelector)
    monkeypatch.setattr(agent_line, "_SELECT_LIMIT", 4)
    hub = AgentHub()
    keys = [new_key() for _ in range(3)]
    links = [hub.open(key) for key in keys]

    with pytest.raises(OSError, match="process agents"):
        hub.open(new_key())
    hub.open(new_key(), process=False).send(message("thread"))
    links[0].send(message("process"))
    assert len(receive_all(hub, 2)) == 2

    hub.finish(keys[0], timeout=0)
    receive_all(hub, 1, seconds=0.3)
    hub.open(new_key()).send(message("next"))
    assert contents_of(receive_all(hub, 1)) == ["next"]
    hub.close()


def test_line_can_close_before_open_returns(hub, monkeypatch):
    key = new_key()
    monkeypatch.setattr(hub._waker, "set", lambda: hub._lines[key].close())

    link = hub.open(key)

    assert link.calls().get(timeout=5) is None


def test_line_that_the_hub_refuses_leaves_no_file_open(hub, monkeypatch):
    made: list[socket.socket] = []
    open_pair = agent_line._open_pair

    def remember():
        made.extend(pair := open_pair())
        return pair

    monkeypatch.setattr(agent_line, "_open_pair", remember)
    hub.close()

    with pytest.raises(ValueError):
        hub.open(new_key())

    assert [end.fileno() for end in made] == [-1, -1]


def test_line_that_cannot_be_watched_stops_nobody_else(hub, receiving, monkeypatch):
    good, bad = hub.open(new_key()), new_key()
    good.send(message("before"))
    wait_until(lambda: len(receiving) == 1)
    register = hub._selector.register

    def refuse(*args):
        monkeypatch.setattr(hub._selector, "register", register)
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(hub._selector, "register", refuse)
    link = hub.open(bad)

    assert link.calls().get(timeout=5) is None
    with pytest.raises(ValueError):
        hub.tell(bad, call("lost"))
    good.send(message("after"))
    hub.open(new_key()).send(message("new"))
    wait_until(lambda: len(receiving) == 3)


def test_wait_that_fails_does_not_end_the_reading(hub, monkeypatch):
    received: list[str] = []
    errors: list[str] = []

    class Logger:
        def error(self, text):
            errors.append(text)

        def __getattr__(self, level):
            return lambda text: None

    failing = Event()
    real = hub._selector.select

    def select_or_fail(timeout=None):
        if failing.is_set():
            raise ValueError("too many file descriptors in select()")
        return real(timeout)

    monkeypatch.setattr(hub._selector, "select", select_or_fail)
    handler = ChannelHandler(
        hub, lambda item: received.append(item[1].result), "Test", Logger(), 0.05
    )
    handler.start()
    failing.set()
    time.sleep(0.5)
    assert handler.is_running()
    failing.clear()

    hub.open(new_key()).send(message("a"))
    wait_until(lambda: received == ["a"])
    assert 0 < len(errors) < 50 and "too many" in errors[0]
    handler.stop()
