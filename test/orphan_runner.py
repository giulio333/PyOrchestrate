"""Run agents that outlive their orchestrator: see test_agent_line_running.py."""

import multiprocessing
import os
from pathlib import Path
import sys
import time

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseProcessAgent
from PyOrchestrate.core.utilities.event import AgentEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage


class Orphan(BaseProcessAgent):
    """Once told, sends more than the line can hold, and ends."""

    class Config(BaseProcessAgent.Config):
        folder: Path = Path()

    config: Config

    def execute(self):
        super().execute()
        (self.config.folder / f"{self.name}.{os.getpid()}").touch()
        while not (self.config.folder / f"end {self.name}").exists():
            time.sleep(0.02)
        message = ServiceMessage.create_status(
            self.name, "success", AgentEvent.AGENT_HEARTBEAT.value
        )
        message.payload["padding"] = bytes(5_000_000)
        self.send_message(message)


def main(method: str, folder: str) -> None:
    multiprocessing.set_start_method(method)
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, run_mode=RunMode.DAEMON)
    )
    engine.start()
    # The second one inherits, with a fork, copies of what the first one uses.
    for name in ("first", "second"):
        template = AgentTemplate(Orphan, Orphan.Config(folder=Path(folder)))
        engine.apply(DeploymentSpec(name, template, 1))
        while engine.workload(name).ready != 1:
            time.sleep(0.01)
    time.sleep(120)


if __name__ == "__main__":
    main(*sys.argv[1:])
