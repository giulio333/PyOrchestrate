"""Expose a Service on localhost. Run with uv run --extra web python."""

from time import monotonic, sleep

import uvicorn

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator, ServiceSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.web_interface.gateway import RouteSpec, create_gateway_app


class ReportWorker(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Summarize a report")
    def summarize(self, title: str) -> str:
        return f"{title} summarized"


def main() -> None:
    orchestrator = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=1)
    )
    orchestrator.apply_service(ServiceSpec("reports", "report-workers"))
    orchestrator.start()
    try:
        orchestrator.apply(
            DeploymentSpec("report-workers", AgentTemplate(ReportWorker), 1)
        )
        deadline = monotonic() + 10
        while not orchestrator.workload("report-workers").ready:
            if monotonic() >= deadline:
                raise TimeoutError("Report worker did not become ready")
            sleep(0.01)

        app = create_gateway_app(
            orchestrator,
            [
                RouteSpec(
                    service="reports", path="/reports", capabilities=("summarize",)
                )
            ],
        )
        uvicorn.run(app, host="127.0.0.1", port=8001, workers=1)
    finally:
        orchestrator.shutdown()


if __name__ == "__main__":
    main()
