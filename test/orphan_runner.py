"""Run agents that outlive their orchestrator: see test_agent_line_running.py."""

import multiprocessing
import os
from pathlib import Path
import sys
import time

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
)
from PyOrchestrate.core.agent import BaseProcessAgent, PoolProcessAgent
from PyOrchestrate.core.messages import CapabilityResult

NAMES = ("first", "second")
LONG = 60.0
"""An ``agent_stop_timeout`` that ends no agent during the test."""


def tell_pid(folder: Path, name: str) -> None:
    (folder / f"{name}.{os.getpid()}").touch()


def send_more_than_the_line_holds(agent) -> None:
    agent.send_message(CapabilityResult("no such call", bytes(5_000_000)))


class Orphan(BaseProcessAgent):
    """Once told, sends more than the line can hold, and ends.

    It does not look at its stop event, so it stays after its orchestrator, until
    ``LONG`` has passed.
    """

    class Config(BaseProcessAgent.Config):
        folder: Path = Path()

    config: Config

    def execute(self):
        super().execute()
        tell_pid(self.config.folder, self.name)
        while not (self.config.folder / f"end {self.name}").exists():
            time.sleep(0.02)
        send_more_than_the_line_holds(self)


class OrphanPool(PoolProcessAgent):
    """Does the same when its Jobs are done."""

    class Config(PoolProcessAgent.Config):
        folder: Path = Path()

    config: Config

    def setup(self):
        super().setup()
        tell_pid(self.config.folder, self.name)

    def on_close(self):
        super().on_close()
        send_more_than_the_line_holds(self)


def helper(folder: Path) -> None:
    """What a program may fork next to its orchestrator."""
    tell_pid(folder, "helper")
    time.sleep(120)


def main(method: str, path: str, case: str) -> None:
    multiprocessing.set_start_method(method)
    folder = Path(path)
    orphan = AgentTemplate(Orphan, Orphan.Config(folder=folder))

    def pool(*workloads) -> AgentTemplate:
        config = OrphanPool.Config(
            folder=folder,
            workloads=list(workloads),
            orchestrator_config=Orchestrator.Config(
                enable_command_interface=False, agent_stop_timeout=LONG
            ),
        )
        return AgentTemplate(OrphanPool, config)

    engine = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            run_mode=RunMode.DAEMON,
            agent_stop_timeout=LONG,
        )
    )
    engine.start()
    if case == "in a pool":
        first, second = (DeploymentSpec(name, orphan, 1) for name in NAMES)
        engine.apply(JobSpec("pool", pool(first, second)))
    else:
        # The second one inherits, with a fork, copies of what the first one uses.
        first = pool(JobSpec("task", orphan)) if case == "pool" else orphan
        for name, template in zip(NAMES, (first, orphan)):
            engine.apply(DeploymentSpec(name, template, 1))
            while engine.workload(name).ready != 1:
                time.sleep(0.01)
        multiprocessing.Process(target=helper, args=(folder,)).start()
    time.sleep(120)


if __name__ == "__main__":
    main(*sys.argv[1:])
