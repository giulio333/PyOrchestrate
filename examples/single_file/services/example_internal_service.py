"""Call a Service between managed agents without the command interface.

Run with: uv run python examples/single_file/services/example_internal_service.py
"""

from PyOrchestrate import (
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    OutcomeKind,
    ServiceSpec,
)
from PyOrchestrate.agent import BaseThreadAgent, capability


class ReportWorker(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Summarize a report")
    def summarize(self, title: str) -> str:
        return f"{title} summarized by {self.name}"


class ReportClient(BaseThreadAgent):
    def execute(self):
        super().execute()
        # The client only needs the Service name and the capability contract.
        result = self.call_service("reports", "summarize", {"title": "Weekly report"})
        print(result)


def main():
    config = Orchestrator.Config(enable_command_interface=False, max_workers=2)
    with Orchestrator(config) as orchestrator:
        # Publish a stable name that resolves to the workload's ready replica.
        orchestrator.apply_service(ServiceSpec("reports", workload="report-workers"))
        orchestrator.apply(DeploymentSpec("report-workers", ReportWorker, 1))
        orchestrator.wait("report-workers", timeout=10)

        orchestrator.apply(JobSpec("report-client", ReportClient))
        client = orchestrator.wait("report-client", timeout=10)
        if client.result is not OutcomeKind.SUCCEEDED:
            raise RuntimeError(f"Report client failed: {client.reason}")
        # The worker has no end of its own: without this the block would wait for it.
        orchestrator.shutdown()


if __name__ == "__main__":
    main()
