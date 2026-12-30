"""Run a finite process Job with two typed ConfigMap bindings."""

import multiprocessing

from PyOrchestrate import (
    ConfigMapRef,
    ConfigMapSpec,
    JobSpec,
    Orchestrator,
    OutcomeKind,
)
from PyOrchestrate.agent import BaseProcessAgent


class Report(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        batch_size: int = 1
        report_title: str = "Untitled report"

    config: Config

    def execute(self) -> None:
        print(
            f"Generating '{self.config.report_title}' for {self.config.batch_size} records"
        )


def main() -> None:
    report_settings = ConfigMapSpec(
        name="report-settings",  # The name used by workload references.
        data={
            "batch": 4,
            "title": "Daily summary",
        },
    )
    batch_ref = ConfigMapRef(
        name="report-settings",  # Which map to read.
        key="batch",  # Which value to read from it.
    )
    title_ref = ConfigMapRef(
        name="report-settings",
        key="title",
    )

    # The block waits for the finite Job to finish, then the engine stops.
    with Orchestrator(enable_command_interface=False) as engine:
        # Publish the map before applying a Job that uses it.
        engine.apply_config_map(report_settings)

        # Applying the Job resolves and validates the binding before launch.
        engine.apply(
            JobSpec(
                "report",
                Report,
                # Bind two typed fields to separate keys in the same map.
                config_refs={
                    "batch_size": batch_ref,
                    "report_title": title_ref,
                },
            )
        )

    assert engine.workload("report").result is OutcomeKind.SUCCEEDED


if __name__ == "__main__":
    multiprocessing.set_start_method("spawn")
    main()
