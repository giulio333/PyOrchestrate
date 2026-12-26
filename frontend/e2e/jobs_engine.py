"""A program with a Job that cannot succeed, for the browser tests of the manifest page.

``python jobs_engine.py <zmq port>`` runs until its standard input is closed. At each
line it reads there it applies the Job again, with one more attempt.
"""

import multiprocessing
import os
import sys

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseThreadAgent


class Server(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Download(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        url: str = ""

    config: Config

    def execute(self):
        super().execute()
        if not self.config.url.endswith("/right"):
            raise RuntimeError("404 Not Found")


def download(attempts: int) -> JobSpec:
    config = Download.Config(url="https://example.com/wrong")
    return JobSpec("download", AgentTemplate(Download, config), attempts)


def main() -> None:
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{sys.argv[1]}",
        )
    )
    engine.start()
    try:
        engine.apply(DeploymentSpec("app", AgentTemplate(Server), 1))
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
