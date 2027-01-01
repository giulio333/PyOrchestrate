"""A program with Jobs that cannot succeed, for the browser tests of the manifest page.

``download`` has a wrong URL and has failed. ``export`` waits to be run, takes its URL from
a ConfigMap that is gone, and has a setting that no manifest can hold.

``python jobs_engine.py <zmq port>`` runs until its standard input is closed. At each
line it reads there it applies ``download`` again, with one more attempt.
"""

import multiprocessing
import os
from pathlib import Path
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
from PyOrchestrate.core.agent import BaseThreadAgent


class Server(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Download(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        url: str = ""
        folder: Path = Path("/tmp")

    config: Config

    def execute(self):
        super().execute()
        if not self.config.url.endswith("/right"):
            raise RuntimeError("404 Not Found")


class Slow(BaseThreadAgent):
    """It takes its time to stop."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()
        time.sleep(4)


def download(attempts: int) -> JobSpec:
    config = Download.Config(url="https://example.com/wrong")
    return JobSpec("download", AgentTemplate(Download, config), attempts)


def define_export(engine: Orchestrator) -> None:
    engine.apply_config_map(ConfigMapSpec("site", {"url": "https://example.com/right"}))
    refs = {"url": ConfigMapRef("site", "url")}
    config = Download.Config(folder=Path("/data"))
    template = AgentTemplate(Download, config, config_refs=refs)
    engine.apply(JobSpec("export", template, max_attempts=2, start="manual"))
    engine.remove_config_map("site")


def main() -> None:
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{sys.argv[1]}",
            allowed_commands={"console": "development"},
        )
    )
    engine.start()
    try:
        engine.apply(DeploymentSpec("app", AgentTemplate(Server), 1))
        define_export(engine)
        attempts = 1
        engine.apply(download(attempts))
        # Not sys.stdin.read(), for the reason given in engine.py.
        while os.read(sys.stdin.fileno(), 1024):
            attempts += 1
            engine.apply(download(attempts))
    finally:
        engine.shutdown()


if __name__ == "__main__":
    # spawn, as in engine.py.
    multiprocessing.set_start_method("spawn")
    main()
