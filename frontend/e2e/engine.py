"""The orchestrator behind the browser tests, with the workloads of the mockup.

It runs until its standard input is closed, so it does not outlive the test
runner: ``python engine.py <zmq port> [--extra <name>]... [--empty] [--history <n>]
[--commands <preset or names>]``
"""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
import multiprocessing
import os
import queue
import sys
import time
from typing import Annotated, Literal

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
    ServiceSpec,
)
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
    PeriodicThreadAgent,
    PoolThreadAgent,
)
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.logs.line import LogSource


class Collector(BaseProcessAgent):
    """Collects the readings of a floor."""

    class Config(BaseProcessAgent.Config):
        source: str = "floor-1"
        interval: float = 1.0

    config: Config

    def setup(self):
        super().setup()
        time.sleep(float(os.environ.get("CONSOLE_SLOW_START", "0")))

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Publisher(BaseThreadAgent):
    """Sends what was collected."""  # The one class with nothing to correct.

    def execute(self):
        """Wait to be stopped."""
        super().execute()
        self.control_events.stop_event.wait()


class Report(BaseThreadAgent):
    """A Job that succeeds at once."""

    def execute(self):
        super().execute()


class Cleanup(BaseThreadAgent):
    """Removes what is no longer needed."""

    def execute(self):
        super().execute()
        raise RuntimeError("disk full")


class Markup(BaseThreadAgent):
    """Fails with a reason that a page must not read as HTML."""

    def execute(self):
        super().execute()
        raise RuntimeError("<img src=x onerror=alert(1)>")


class Export(BaseThreadAgent):
    """A Job that goes on until it is stopped."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Halfway(BaseThreadAgent):
    """A Job that says it got to 63 per cent, and stays there."""

    def execute(self):
        super().execute()
        self.report_progress(63)
        self.control_events.stop_event.wait()


@dataclass(frozen=True)
class QueueState:
    pending: Annotated[int, "Messages waiting in the queue"]
    processed: int
    phase: Literal["idle", "busy"]
    last_error: str | None = None


class Reporter(BaseThreadAgent):
    """Says how its queue is going, once."""

    def execute(self):
        super().execute()
        self.report_state(QueueState(pending=42, processed=18204, phase="busy"))
        self.control_events.stop_event.wait()


@dataclass(frozen=True)
class ShortState:
    pending: Annotated[int, "Messages waiting in the queue"]
    processed: int
    phase: Literal["idle", "busy"]


class Lone(BaseThreadAgent):
    """Reports three fields, as many as line up with the table of the replicas."""

    def execute(self):
        super().execute()
        self.report_state(ShortState(42, 18204, "busy"))
        self.control_events.stop_event.wait()


class Audit(BaseThreadAgent):
    """Says how far it got, then fails."""

    def execute(self):
        super().execute()
        self.report_state(QueueState(7, 1200, "idle", "<b>disk full</b>"))
        raise RuntimeError("disk full")


class Lingering(BaseThreadAgent):
    """Takes its time to stop, so its workload stays listed while it is removed."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()
        time.sleep(6)


class Sampler(PeriodicThreadAgent):
    """Reads the sensors of a floor.

    It keeps the last reading. <img src=x onerror=alert(1)>
    """

    class Config(PeriodicThreadAgent.Config):
        floor: str = "default-secret"

    config: Config
    latest: float

    def cycle(self):
        """Takes the place of the template's, which is the mistake to show."""
        self.control_events.stop_event.wait(0.2)

    def runner(self):
        """Read every sensor once."""
        super().runner()

    @capability(description="The last reading", timeout=2.0)
    def reading(self, digits: int = 1) -> float:
        return round(0.0, digits)

    def average(self, values: list[float]) -> float:
        """Return the mean of some readings."""
        return sum(values) / len(values)


class Counting(PeriodicThreadAgent):
    """What another class is made of."""

    def setup(self):
        """Start from zero."""
        super().setup()
        self.count = 0

    @staticmethod
    def unit() -> str:
        """Name what is counted."""
        return "ticks"


class Ticker(Counting):
    """Counts. Its template is used as it should be."""

    def runner(self):
        """Count one more."""
        super().runner()
        self._add()

    @property
    def half(self) -> float:
        """Half of the count."""
        return self.count / 2

    def _add(self) -> None:
        self.count += 1


def newer_ticker() -> type[PeriodicThreadAgent]:
    """The same class once its file has changed: only a rollout brings it in."""

    class NewerTicker(Ticker):
        """Counts, in a newer way."""

    NewerTicker.__name__ = "Ticker"
    return NewerTicker


class Hasty(LoopingThreadAgent):
    """Starts without waiting for the orchestrator."""

    def setup(self):
        """Forget the call to the template, which is the mistake to show."""

    def cycle(self):
        """Wait a little."""
        super().cycle()
        self.control_events.stop_event.wait(0.2)


# What the writer is to write next: a level and a message.
SAID: queue.SimpleQueue[tuple[str, str]] = queue.SimpleQueue()


class Writer(BaseThreadAgent):
    """Writes what the test tells it to."""

    def execute(self):
        super().execute()
        while not self.control_events.stop_event.is_set():
            try:
                level, message = SAID.get(timeout=0.05)
            except queue.Empty:
                continue
            self.logger.log(level, message)


class Drain(LoopingProcessAgent):
    """Empties a queue."""

    class Config(LoopingProcessAgent.Config):
        longest_waiting_batches: (
            dict[str, tuple[int, list[dict[str, float | None]]]] | None
        ) = None

    config: Config

    def cycle(self):
        super().cycle()
        self.control_events.stop_event.wait(0.2)

    def on_stop(self):
        """Say that the queue is closed."""
        super().on_stop()


class Crew(PoolThreadAgent):
    """Keeps some agents of its own at work."""

    class Config(PoolThreadAgent.Config):
        workloads = [DeploymentSpec("worker", AgentTemplate(Publisher), 1)]
        orchestrator_config = Orchestrator.Config(
            run_mode=RunMode.DAEMON, enable_command_interface=False
        )

    config: Config


def made(doc: str) -> type[BaseThreadAgent]:
    """Classes with one name: only their order tells them apart."""

    class Made(BaseThreadAgent):
        __doc__ = doc

        def execute(self):
            """Wait to be stopped."""
            super().execute()
            self.control_events.stop_event.wait()

    return Made


def add_classes(engine: Orchestrator) -> None:
    engine.apply(DeploymentSpec("sampler", AgentTemplate(Sampler), 1))
    engine.apply_service(ServiceSpec("collector", "collector"))


def add_done_jobs(engine: Orchestrator) -> None:
    """Jobs that end after cleanup has failed, one after the other."""

    def wait_for(name: str) -> None:
        while engine.workload(name).result is None:
            time.sleep(0.01)

    wait_for("cleanup")
    for number in range(1, 7):
        engine.apply(JobSpec(f"done-{number}", AgentTemplate(Report)))
        wait_for(f"done-{number}")


# What only one test needs, added with --extra <name>.
EXTRAS: dict[str, Callable[[Orchestrator], object]] = {
    "export": lambda engine: engine.apply(JobSpec("export", AgentTemplate(Export))),
    "done": add_done_jobs,
    "halfway": lambda engine: engine.apply(JobSpec("backup", AgentTemplate(Halfway))),
    "reporting": lambda engine: [
        engine.apply(DeploymentSpec("queue", AgentTemplate(Reporter), 2)),
        engine.apply(DeploymentSpec("lone", AgentTemplate(Lone), 1)),
        engine.apply(JobSpec("audit", AgentTemplate(Audit))),
    ],
    "odd": lambda engine: engine.apply(
        DeploymentSpec("a/b <i>x</i>", AgentTemplate(Publisher), 1)
    ),
    # Two names that an address matched whatever its case takes for one.
    "twins": lambda engine: [
        engine.apply(JobSpec(name, AgentTemplate(Report))) for name in ("Twin", "twin")
    ],
    "hasty": lambda engine: engine.apply(
        DeploymentSpec("hasty", AgentTemplate(Hasty), 1)
    ),
    "markup": lambda engine: engine.apply(JobSpec("markup", AgentTemplate(Markup))),
    "manual": lambda engine: engine.apply(
        JobSpec("on-demand", AgentTemplate(Report), start="manual")
    ),
    "import": lambda engine: engine.apply(JobSpec("import", AgentTemplate(Export))),
    # One name that is the address of the other, once encoded.
    "percent": lambda engine: [
        engine.apply(DeploymentSpec(name, AgentTemplate(Publisher), count))
        for name, count in (("a/b", 1), ("a%2Fb", 2))
    ],
    "long": lambda engine: engine.apply(JobSpec("e" * 120, AgentTemplate(Export))),
    "lingering": lambda engine: engine.apply(
        DeploymentSpec("lingering", AgentTemplate(Lingering), 1)
    ),
    "classes": add_classes,
    "ticker": lambda engine: engine.apply(
        DeploymentSpec("ticker", AgentTemplate(Ticker), 1)
    ),
    "drain": lambda engine: engine.apply(
        DeploymentSpec("drain", AgentTemplate(Drain), 1)
    ),
    "crew": lambda engine: engine.apply(DeploymentSpec("crew", AgentTemplate(Crew), 1)),
    "writer": lambda engine: engine.apply(
        DeploymentSpec("writer", AgentTemplate(Writer), 1)
    ),
    "namesakes": lambda engine: [
        engine.apply(DeploymentSpec(name, AgentTemplate(made(doc)), 1))
        for name, doc in (("made-a", "The first one."), ("made-b", "The second one."))
    ],
    # Replicas started from now on take a while to be ready.
    "slow": lambda engine: os.environ.update(CONSOLE_SLOW_START="3"),
}


def collector(**config: float) -> AgentTemplate:
    refs = {"source": ConfigMapRef("site", "source")}
    return AgentTemplate(Collector, Collector.Config(**config), config_refs=refs)


def add_workloads(engine: Orchestrator) -> None:
    engine.apply_config_map(ConfigMapSpec("site", {"source": "floor-2"}))
    engine.apply(DeploymentSpec("collector", collector(), 3))
    engine.apply(DeploymentSpec("publisher", AgentTemplate(Publisher), 1))
    engine.apply(JobSpec("nightly-report", AgentTemplate(Report)))
    engine.apply(JobSpec("cleanup", AgentTemplate(Cleanup)))


def forget(engine: Orchestrator, name: str) -> None:
    engine.remove(name)
    while any(item.name == name for item in engine.workloads()):
        time.sleep(0.01)


def write(engine: Orchestrator, command: str, rest: str) -> bool:
    """Have the writer write; False if the command is about something else.

    ``say <level> <message>`` is one line, ``flood <n>`` that many at once and
    ``long <n>`` one of n characters. ``lose <n>`` says that its last n lines were lost,
    as the end of an agent in a process does: one in a thread never loses any.
    """
    if command == "say":
        level, message = rest.split(" ", 1)
        SAID.put((level, message))
    elif command == "flood":
        for number in range(1, int(rest) + 1):
            SAID.put(("INFO", f"Line {number}"))
    elif command == "long":
        SAID.put(("INFO", "x" * int(rest)))
    elif command == "lose":
        assert engine._log_collector is not None
        source = LogSource("writer", "writer", "0" * 32, 1)
        engine._log_collector.finish(source, int(rest))
    else:
        return False
    return True


def obey(engine: Orchestrator) -> None:
    """Do what the test writes, one command a line, until the input is closed.

    ``remove <name>`` forgets a workload; ``swap <name>`` then creates it again
    with the other type; ``rollout collector`` replaces its replicas with those of
    a new revision. ``replace <name>`` gives a Deployment another class, for ``ticker``
    one of the same name, which its replicas take only with ``finish <name>``. The
    commands of ``write`` are for the workload of ``--extra writer``.
    """
    while received := os.read(sys.stdin.fileno(), 1024):
        for line in received.decode().splitlines():
            command, name = line.split(" ", 1)
            if write(engine, command, name):
                continue
            if command == "rollout":
                engine.apply(DeploymentSpec(name, collector(interval=2.0), 3))
                engine.rollout(name)
                continue
            if command == "replace":
                agent = newer_ticker() if name == "ticker" else Lingering
                engine.apply(DeploymentSpec(name, AgentTemplate(agent), 1))
                continue
            if command == "finish":
                engine.rollout(name)
                continue
            was_job = engine.workload(name).workload_type == "job"
            forget(engine, name)
            if command == "swap" and was_job:
                engine.apply(DeploymentSpec(name, AgentTemplate(Publisher), 1))
            elif command == "swap":
                engine.apply(JobSpec(name, AgentTemplate(Export)))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("--extra", action="append", default=[])
    parser.add_argument("--empty", action="store_true", help="no workloads at all")
    parser.add_argument("--history", type=int, help="history_max_events")
    parser.add_argument("--commands", help="allowed_commands: a preset, or names")
    args = parser.parse_args()
    commands = args.commands
    if commands and "," in commands:
        commands = set(commands.split(","))
    unknown = [name for name in args.extra if name not in EXTRAS]
    if unknown:
        parser.error(f"unknown extra: {', '.join(unknown)}")
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{args.port}",
            max_workers=12,
            history_max_events=args.history,
            # So that the steps of a rollout stay well within what the page joins.
            min_ready_time=0.5,
            allowed_commands=commands,
        )
    )
    engine.start()
    try:
        if not args.empty:
            add_workloads(engine)
        for name in args.extra:
            EXTRAS[name](engine)
        # Not sys.stdin.read(): that holds the lock of the buffer, which a forked
        # agent process (Linux) takes to close stdin, so it would never start.
        obey(engine)
    finally:
        engine.shutdown()


if __name__ == "__main__":
    # spawn, not the fork of Linux: forking while other threads are busy hangs
    # agent processes at random, and these tests are about the console.
    multiprocessing.set_start_method("spawn")
    main()
