"""An orchestrator with something to look at, and the web console over it.

    python examples/web_interface_example.py
    python examples/web_interface_example.py --port 8001   # if 8000 is taken

It needs the web extra, and the manifest one for the settings and the Manifest
page: ``pip install "PyOrchestrate[web,manifest]"``. Open the address
it prints, and stop both with Ctrl-C.
"""

import argparse
import random

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
)
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.web_interface.server import PyOrchestrateWebServer, WebServerConfig

ORCHESTRATOR_ADDRESS = "tcp://127.0.0.1:5555"


class Collector(BaseThreadAgent):
    """A replica that works until it is told to stop."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Sensor(BaseThreadAgent):
    """A replica that loses its connection now and then, and is replaced."""

    def execute(self):
        super().execute()
        if not self.control_events.stop_event.wait(random.uniform(20, 60)):
            raise RuntimeError("connection lost")


class Report(BaseThreadAgent):
    """A Job that succeeds after a few seconds."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(5)


class Cleanup(BaseThreadAgent):
    """A Job that fails."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(3)
        raise RuntimeError("disk full")


def add_workloads(engine: Orchestrator) -> None:
    engine.apply(DeploymentSpec("collector", AgentTemplate(Collector), replicas=3))
    engine.apply(DeploymentSpec("sensor", AgentTemplate(Sensor), replicas=2))
    engine.apply(JobSpec("nightly-report", AgentTemplate(Report)))
    engine.apply(JobSpec("cleanup", AgentTemplate(Cleanup)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Try the web console")
    parser.add_argument("--port", type=int, default=8000, help="port of the console")
    port = parser.parse_args().port

    engine = Orchestrator(
        Orchestrator.Config(
            # Stay up also with no workload left, until Ctrl-C.
            run_mode=RunMode.DAEMON,
            command_zmq_address=ORCHESTRATOR_ADDRESS,
            max_workers=12,
            # Every command, so the console can scale and cancel.
            allowed_commands="development",
        )
    )
    server = PyOrchestrateWebServer(
        WebServerConfig(port=port, socket_path=ORCHESTRATOR_ADDRESS, allow_control=True)
    )
    engine.start()
    try:
        add_workloads(engine)
        print(f"\nWeb console: http://127.0.0.1:{port}/  (Ctrl-C stops it)\n")
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        engine.shutdown()


if __name__ == "__main__":
    main()
