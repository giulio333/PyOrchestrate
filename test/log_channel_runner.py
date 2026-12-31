"""Write log lines from other processes, in a fresh interpreter: see test_log_channel.py.

It prints what the collector received, as JSON.
"""

import json
import multiprocessing
from multiprocessing.connection import Connection
import os
import signal
import sys
import threading
import time

from loguru import logger

from PyOrchestrate.core.logs import outlet
from PyOrchestrate.core.logs.collector import LogAddress, LogCollector
from PyOrchestrate.core.logs.line import LogLine, LogSource
from PyOrchestrate.core.logs.outlet import logs_for
from PyOrchestrate.core.logs.store import LogQuery, MemoryLogStore

ROUNDS = 8
KILL = getattr(signal, "SIGKILL", signal.SIGTERM)  # On Windows any signal kills.
FLOOD = 20_000


def source(agent: str) -> LogSource:
    return LogSource(agent, "work", "0" * 32, 1)


class GatedStore(MemoryLogStore):
    """Holds the thread that reads the channel while its gate is closed."""

    def __init__(self) -> None:
        super().__init__(2 * FLOOD, lambda _: True)
        self.gate = threading.Event()
        self.gate.set()

    def add(self, line: LogLine) -> None:
        self.gate.wait()
        super().add(line)


def wait_until(condition, timeout: float = 10) -> bool:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    return condition()


def levels(address: LogAddress, agent: str) -> None:
    """Write a line at some levels, one of which only this process knows."""
    logger.remove()
    logger.level("AUDIT", no=35)
    logs = logs_for(address, source(agent), process=True)
    log = logs.attach(logger, "DEBUG")
    for level in ("TRACE", "INFO", "WARNING", "AUDIT", "ERROR"):
        log.log(level, f"said at {level}")
    logger.info("of nobody")
    logs.close()


def forever(address: LogAddress, agent: str) -> None:
    logger.remove()
    log = logs_for(address, source(agent), process=True).attach(logger, "DEBUG")
    while True:
        log.info("x" * 200)


def once(address: LogAddress, agent: str) -> None:
    logger.remove()
    logs = logs_for(address, source(agent), process=True)
    logs.attach(logger, "DEBUG").info("here")
    logs.close()


def flood(address: LogAddress, agent: str, pipe: Connection, lines: int) -> None:
    """Write a lot, tell how long it took, and close when told to."""
    logger.remove()
    logs = logs_for(address, source(agent), process=True)
    log = logs.attach(logger, "DEBUG")
    started = time.perf_counter()
    for _ in range(lines):
        log.info("x" * 600)
    log.error("the one that matters")
    pipe.send(time.perf_counter() - started)
    pipe.recv()
    logs.close()


def order(collector: LogCollector, store: GatedStore) -> object:
    start(levels, collector, "a").join()
    wait_until(lambda: store.read(LogQuery(min_level_no=40)).errors == 1)
    page = store.read(LogQuery())
    return {
        "lines": [[line.level, line.level_no, line.message] for _, line in page.lines],
        "sources": page.lines[0][1].source == source("a"),
        "warnings": page.warnings,
    }


def kill(collector: LogCollector, store: GatedStore) -> object:
    """Kill a writer again and again: the next one must be heard."""
    heard = 0
    for number in range(ROUNDS):
        victim = start(forever, collector, f"victim-{number}")
        wait_until(lambda: received(store, victim.name) > 500)
        os.kill(victim.pid, KILL)
        victim.join()
        start(once, collector, f"next-{number}").join(10)
        heard += wait_until(lambda: received(store, f"next-{number}") == 1, 3)
    collector.ended(source("victim-0"), "Process exited unexpectedly")
    collector.ended(source("next-0"), None)
    wait_until(lambda: store.read(LogQuery()).errors == 1)
    time.sleep(0.2)
    added = [line for _, line in store.read(LogQuery()).lines if line.by_orchestrator]
    return {"heard": heard, "added": [[line.level, line.message] for line in added]}


def starts(collector: LogCollector, store: GatedStore) -> object:
    """Start writers while the threads of this process write."""
    logger.remove()
    done = threading.Event()

    def write(number: int) -> None:
        logs = logs_for(collector, source(f"thread-{number}"), process=False)
        log = logs.attach(logger, "DEBUG")
        while not done.is_set():
            log.info("x" * 200)
        logs.close()

    threads = [threading.Thread(target=write, args=(number,)) for number in range(3)]
    for thread in threads:
        thread.start()
    writers = [start(once, collector, f"process-{number}") for number in range(20)]
    heard = sum(
        wait_until(lambda: received(store, writer.name) == 1) for writer in writers
    )
    done.set()
    for thread in threads:
        thread.join()
    return {"heard": heard}


def full(collector: LogCollector, store: GatedStore) -> object:
    """Flood a collector that reads, then one that does not until the end."""
    took = []
    for agent in ("read", "unread"):
        here, there = multiprocessing.Pipe()
        if agent == "unread":
            store.gate.clear()
        writer = start(flood, collector, agent, there, FLOOD)
        took.append(here.recv())
        store.gate.set()
        here.send("close")
        writer.join()
    wait_until(lambda: store.read(LogQuery(agent="unread")).errors == 1)
    time.sleep(0.5)
    lines = [
        line for _, line in store.read(LogQuery(agent="unread", limit=2 * FLOOD)).lines
    ]
    return {
        "took": took,
        "error": any(line.message == "the one that matters" for line in lines),
        "received": sum(not line.by_orchestrator for line in lines),
        "not_received": sum(line.not_received for line in lines),
        "written": FLOOD + 1,
    }


def tail(collector: LogCollector, store: GatedStore) -> object:
    """Let agents close as soon as the collector, left behind, reads again."""
    accounted = []
    for number in range(10):
        here, there = multiprocessing.Pipe()
        store.gate.clear()
        writer = start(flood, collector, f"tail-{number}", there, 4000)
        here.recv()
        store.gate.set()
        here.send("close")
        writer.join()
        seen = LogQuery(agent=writer.name, limit=2 * FLOOD)
        wait_until(lambda: account(store, seen) == 4001, 1)
        accounted.append(account(store, seen))
    return {"accounted": accounted}


def forked(collector: LogCollector, store: GatedStore) -> object:
    """Fork from an agent, as its own code may do, while the store is busy."""
    logger.remove()
    logs = logs_for(collector, source("agent"), process=False)
    log = logs.attach(logger, "DEBUG")
    log.info("here")
    with store._lock:
        child = os.fork()
        if child == 0:
            log.info("of a process the collector knows nothing of")
            os._exit(0)
    gone = 0
    deadline = time.monotonic() + 5
    while not gone and time.monotonic() < deadline:
        gone, _ = os.waitpid(child, os.WNOHANG)
        time.sleep(0.005)
    if not gone:
        os.kill(child, signal.SIGKILL)
    logs.close()
    return {"heard": received(store, "agent"), "ended": bool(gone)}


def held(collector: LogCollector, store: GatedStore) -> object:
    """Fork an agent while another thread holds the lock of the connections."""
    taken = threading.Event()

    def hold() -> None:
        with outlet._outlets_lock:
            taken.set()
            time.sleep(0.5)

    threading.Thread(target=hold, daemon=True).start()
    taken.wait()
    writer = start(once, collector, "agent")
    writer.join(5)
    ended = not writer.is_alive()
    writer.kill()
    return {"heard": received(store, "agent"), "ended": ended}


def account(store: GatedStore, query: LogQuery) -> int:
    """Count the lines that came and those that are said to be lost."""
    lines = [line for _, line in store.read(query).lines]
    return sum(not line.by_orchestrator for line in lines) + sum(
        line.not_received for line in lines
    )


def start(target, collector: LogCollector, agent: str, *args):
    process = multiprocessing.Process(
        target=target, args=(collector.address, agent, *args), name=agent, daemon=True
    )
    process.start()
    return process


def received(store: GatedStore, agent: str) -> int:
    return store.read(LogQuery(agent=agent)).count


CASES = {
    case.__name__: case for case in (order, kill, starts, full, tail, forked, held)
}


def main(case: str, method: str) -> None:
    multiprocessing.set_start_method(method)
    store = GatedStore()
    collector = LogCollector(store, "DEBUG")
    print(json.dumps(CASES[case](collector, store)), flush=True)
    collector.close()


if __name__ == "__main__":
    main(*sys.argv[1:])
