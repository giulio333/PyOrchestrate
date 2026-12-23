"""The orchestrator behind the browser tests, with the workloads of the mockup.

It runs until its standard input is closed, so it does not outlive the test
runner: ``python engine.py <zmq port> [--extra <name>]... [--empty] [--history <n>]``
"""

import argparse
from collections.abc import Callable
import multiprocessing
import os
import sys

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


# Workloads that only one test needs, added with --extra <name>.
EXTRAS: dict[str, Callable[[Orchestrator], None]] = {}


def add_workloads(engine: Orchestrator) -> None:
    engine.apply_config_map(ConfigMapSpec("site", {"source": "floor-2"}))
    collector = AgentTemplate(
        Collector, config_refs={"source": ConfigMapRef("site", "source")}
    )
    engine.apply(DeploymentSpec("collector", collector, 3))
    engine.apply(DeploymentSpec("publisher", AgentTemplate(Publisher), 1))
    engine.apply(JobSpec("nightly-report", AgentTemplate(Report)))
    engine.apply(JobSpec("cleanup", AgentTemplate(Cleanup)))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("--extra", action="append", default=[])
    parser.add_argument("--empty", action="store_true", help="no workloads at all")
    parser.add_argument("--history", type=int, help="history_max_events")
    args = parser.parse_args()
    unknown = [name for name in args.extra if name not in EXTRAS]
    if unknown:
        parser.error(f"unknown extra: {', '.join(unknown)}")
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{args.port}",
            max_workers=12,
            history_max_events=args.history,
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
        os.read(sys.stdin.fileno(), 1)
    finally:
        engine.shutdown()


if __name__ == "__main__":
    # spawn, not the fork of Linux: forking while other threads are busy hangs
    # agent processes at random, and these tests are about the console.
    multiprocessing.set_start_method("spawn")
    main()
