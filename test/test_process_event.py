"""The event shared with process agents, and the engine paths that set it."""

import multiprocessing
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time

import pytest

from PyOrchestrate.core.utilities.process_event import ProcessEvent

pytestmark = pytest.mark.slow

METHODS = [
    method
    for method in ("spawn", "fork")
    if method in multiprocessing.get_all_start_methods()
]


RUNNER = Path(__file__).with_name("killed_agents_runner.py")


def wait_for(event, waiting, woken):
    waiting.release()
    event.wait()
    woken.release()


def returns_within(function, seconds: float) -> bool:
    thread = Thread(target=function, daemon=True)
    thread.start()
    thread.join(seconds)
    return not thread.is_alive()


@pytest.fixture(params=METHODS)
def context(request):
    return multiprocessing.get_context(request.param)


def test_set_returns_after_a_waiter_was_killed(context):
    event = ProcessEvent(ctx=context)
    waiting, woken = context.Semaphore(0), context.Semaphore(0)
    process = context.Process(target=wait_for, args=(event, waiting, woken))
    process.start()
    assert waiting.acquire(timeout=20)
    time.sleep(0.2)
    process.kill()
    process.join(10)

    assert returns_within(event.set, 5)
    assert event.is_set()


def test_set_wakes_every_waiting_process(context):
    event = ProcessEvent(ctx=context)
    waiting, woken = context.Semaphore(0), context.Semaphore(0)
    processes = [
        context.Process(target=wait_for, args=(event, waiting, woken)) for _ in range(3)
    ]
    for process in processes:
        process.start()
    for _ in processes:
        assert waiting.acquire(timeout=20)
    assert not woken.acquire(timeout=0.2)

    event.set()

    for _ in processes:
        assert woken.acquire(timeout=10)
    for process in processes:
        process.join(10)
        assert process.exitcode == 0


def test_wait_reports_the_state_and_honours_the_timeout():
    event = ProcessEvent()
    started = time.monotonic()
    assert event.wait(0.1) is False
    assert 0.05 < time.monotonic() - started < 2
    assert event.wait(0) is False

    event.set()
    event.set()
    assert event.is_set()
    assert event.wait() is True
    assert event.wait(0) is True

    event.clear()
    assert not event.is_set()
    assert event.wait(0.05) is False


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("action", ["shutdown", "scale"])
def test_engine_stops_agents_that_were_killed(method, action):
    result = subprocess.run(
        [sys.executable, str(RUNNER), method, action],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0
    assert result.stdout == "survivors: []\n"
