"""Expose a Service on localhost.

Run it from Python:

    uv run --extra web python examples/example_http_gateway.py

or let a manifest describe the same resources around the same agent:

    uv run --extra manifest --extra web pyorchestrate run \\
        -f examples/report-orchestrator.yaml --agents examples.example_http_gateway
"""

from time import monotonic, sleep

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    GatewayConfig,
    Orchestrator,
    RouteSpec,
    RunMode,
    ServiceSpec,
)
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability


class ReportWorker(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        suffix: str = "summarized"

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Summarize a report")
    def summarize(self, title: str) -> str:
        return f"{title} {self.config.suffix}"


def main() -> None:
    orchestrator = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            max_workers=1,
            run_mode=RunMode.DAEMON,
            gateway=GatewayConfig(
                routes=(
                    RouteSpec(
                        service="reports", path="/reports", capabilities=("summarize",)
                    ),
                ),
            ),
        )
    )
    orchestrator.apply_service(ServiceSpec("reports", "report-workers"))
    try:
        orchestrator.start()
        orchestrator.apply(
            DeploymentSpec("report-workers", AgentTemplate(ReportWorker), 1)
        )
        deadline = monotonic() + 10
        while not orchestrator.workload("report-workers").ready:
            if monotonic() >= deadline:
                raise TimeoutError("Report worker did not become ready")
            sleep(0.01)
        print("Reports Service ready at http://127.0.0.1:8001/reports", flush=True)
        orchestrator.join()
    except KeyboardInterrupt:
        pass
    finally:
        orchestrator.shutdown()


if __name__ == "__main__":
    main()
