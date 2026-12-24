"""An orchestrator configured by code, for the browser tests of the manifest page.

It has what only a program can set. It runs until its standard input is closed:
``python manifest_engine.py <zmq port>``
"""

import multiprocessing
import os
from pathlib import Path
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
from PyOrchestrate.core.agent import BaseThreadAgent


class Reporter(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        title: str = "default-secret"
        interval: float = 1.0
        output_dir: Path = Path("/tmp")

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


def add_workloads(engine: Orchestrator) -> None:
    engine.apply_config_map(
        ConfigMapSpec("shared", {"title": "<img src=x onerror=alert(1)>"})
    )
    config = Reporter.Config(output_dir=Path("/data"))
    refs = {"title": ConfigMapRef("shared", "title")}
    reporter = AgentTemplate(Reporter, config, config_refs=refs)
    engine.apply(DeploymentSpec("reporter", reporter, 1))
    engine.apply(JobSpec("nightly", AgentTemplate(Reporter)))


def main() -> None:
    address = f"tcp://127.0.0.1:{int(sys.argv[1])}"
    engine = Orchestrator(
        Orchestrator.Config(run_mode=RunMode.DAEMON, command_zmq_address=address)
    )
    engine.start()
    try:
        add_workloads(engine)
        # Not sys.stdin.read(), for the reason given in engine.py.
        while os.read(sys.stdin.fileno(), 1024):
            pass
    finally:
        engine.shutdown()


if __name__ == "__main__":
    # spawn, as in engine.py.
    multiprocessing.set_start_method("spawn")
    main()
