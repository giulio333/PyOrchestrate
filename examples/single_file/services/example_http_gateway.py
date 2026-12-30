"""Expose a Service on localhost. Run with uv run --extra web python."""

from PyOrchestrate import (
    DeploymentSpec,
    GatewayConfig,
    Orchestrator,
    RouteSpec,
    RunMode,
    ServiceSpec,
)
from PyOrchestrate.agent import BaseThreadAgent, capability


class ReportWorker(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Summarize a report")
    def summarize(self, title: str) -> str:
        return f"{title} summarized"


def main() -> None:
    config = Orchestrator.Config(
        enable_command_interface=False,
        max_workers=1,
        run_mode=RunMode.DAEMON,
        gateway=GatewayConfig(
            routes=[
                RouteSpec("reports", path="/reports", capabilities=["summarize"]),
            ],
        ),
    )
    with Orchestrator(config) as orchestrator:
        orchestrator.apply_service(ServiceSpec("reports", "report-workers"))
        orchestrator.apply(DeploymentSpec("report-workers", ReportWorker, 1))
        orchestrator.wait("report-workers", timeout=10)
        # The block goes on until Ctrl+C.
        print("Reports Service ready at http://127.0.0.1:8001/reports", flush=True)


if __name__ == "__main__":
    main()
