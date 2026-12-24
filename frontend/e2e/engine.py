"""The orchestrator behind the browser tests, with the workloads of the mockup.

It runs until its standard input is closed, so it does not outlive the test
runner: ``python engine.py <zmq port> [--extra <name>]... [--empty] [--history <n>]
[--commands <preset or names>]``
"""

import argparse
from collections.abc import Callable
import multiprocessing
import os
import sys
import time

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
)
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent


class Collector(BaseProcessAgent):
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
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Report(BaseThreadAgent):
    """A Job that succeeds at once."""

    def execute(self):
        super().execute()


class Cleanup(BaseThreadAgent):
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


class Lingering(BaseThreadAgent):
    """Takes its time to stop, so its workload stays listed while it is removed."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()
        time.sleep(6)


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
    "odd": lambda engine: engine.apply(
        DeploymentSpec("a/b <i>x</i>", AgentTemplate(Publisher), 1)
    ),
    # Two names that an address matched whatever its case takes for one.
    "twins": lambda engine: [
        engine.apply(JobSpec(name, AgentTemplate(Report))) for name in ("Twin", "twin")
    ],
    "markup": lambda engine: engine.apply(JobSpec("markup", AgentTemplate(Markup))),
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


def obey(engine: Orchestrator) -> None:
    """Do what the test writes, one command a line, until the input is closed.

    ``remove <name>`` forgets a workload; ``swap <name>`` then creates it again
    with the other type; ``rollout collector`` replaces its replicas with those of
    a new revision.
    """
    while received := os.read(sys.stdin.fileno(), 1024):
        for line in received.decode().splitlines():
            command, name = line.split(" ", 1)
            if command == "rollout":
                engine.apply(DeploymentSpec(name, collector(interval=2.0), 3))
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
