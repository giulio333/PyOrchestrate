"""An orchestrator configured by code, for the browser tests of the manifest page.

It has what only a program can set. It runs until its standard input is closed:
``python manifest_engine.py <zmq port> [<gateway port> [<Routes>]]``

With a gateway port it also has a Service and two Routes, of which the one by
hostname cannot be written in a manifest. With 0 Routes the gateway has none.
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
    ServiceSpec,
)
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec


class Reporter(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        title: str = "default-secret"
        interval: float = 1.0
        output_dir: Path = Path("/tmp")

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Result of the latest report")
    def status(self) -> str:
        return "done"


def gateway(port: int, routes: int = 2) -> GatewayConfig:
    plain = RouteSpec(service="reporter", capabilities=("status",), path="/status")
    by_hostname = RouteSpec(
        service="reporter", capabilities=("status",), hostname="reporter.localhost"
    )
    return GatewayConfig(routes=(plain, by_hostname)[:routes], port=port)


def add_workloads(engine: Orchestrator) -> None:
    engine.apply_config_map(
        ConfigMapSpec("shared", {"title": "<img src=x onerror=alert(1)>"})
    )
    # An int for a float is a choice that a manifest cannot write as it is.
    config = Reporter.Config(output_dir=Path("/data"), interval=5)
    refs = {"title": ConfigMapRef("shared", "title")}
    reporter = AgentTemplate(Reporter, config, config_refs=refs)
    engine.apply(DeploymentSpec("reporter", reporter, 1))
    engine.apply(JobSpec("nightly", AgentTemplate(Reporter)))


def main() -> None:
    port, *gateway_options = (int(value) for value in sys.argv[1:])
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{port}",
            allowed_commands={"console": "development"},
            gateway=gateway(*gateway_options) if gateway_options else None,
        )
    )
    engine.start()
    try:
        add_workloads(engine)
        if gateway_options:
            engine.apply_service(ServiceSpec("reporter", "reporter"))
        # Not sys.stdin.read(), for the reason given in engine.py.
        while os.read(sys.stdin.fileno(), 1024):
            pass
    finally:
        engine.shutdown()


if __name__ == "__main__":
    # spawn, as in engine.py.
    multiprocessing.set_start_method("spawn")
    main()
