"""See how the work of an agent is going, with ``report_state()``.

``processor`` has three replicas, each with a queue of its own that grows and
shrinks. ``import-orders`` is a Job that stops halfway, at a row it cannot read:
its last state stays, marked as ended, and tells how far it got.

Run ``uv run python examples/single_file/agents/example_reported_state.py`` and,
from another terminal, read the states::

    uv run pyorchestrate reported-state
    uv run pyorchestrate reported-state processor

To watch them change, start the web console with ``uv run pyorchestrate-web`` (it
needs the ``web`` extra), open http://127.0.0.1:8000 and choose a workload: the
states are under **Reported state**.

Stop the script with Ctrl+C, or with ``uv run pyorchestrate shutdown``.
"""

import random
import time
from dataclasses import dataclass
from typing import Annotated, Literal

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator, RunMode
from PyOrchestrate.agent import BaseThreadAgent, PeriodicThreadAgent

ADDRESS = "tcp://127.0.0.1:5555"


@dataclass(frozen=True)
class QueueState:
    """What a processor shows. The text in Annotated is optional."""

    pending: Annotated[int, "Messages waiting in the queue"]
    processed: int
    phase: Literal["idle", "busy"]


@dataclass(frozen=True)
class ImportState:
    """What the import shows: other fields, so other columns."""

    file: Annotated[str, "The one it is reading"]
    rows: Annotated[int, "Imported so far"]


class Processor(PeriodicThreadAgent):
    """Handle the messages of a simulated queue, a few at a time."""

    class Config(PeriodicThreadAgent.Config):
        execution_interval: float = 0.5

    config: Config

    def setup(self) -> None:
        super().setup()
        self.pending = 20
        self.processed = 0

    def runner(self) -> None:
        super().runner()
        self.pending += random.randint(0, 12)  # New messages arrive.
        handled = min(self.pending, 7)
        self.pending -= handled
        self.processed += handled

        # Call it at every step: at most one state per second is sent, the last one.
        phase: Literal["idle", "busy"] = "busy" if self.pending else "idle"
        self.report_state(QueueState(self.pending, self.processed, phase))


class ImportOrders(BaseThreadAgent):
    """Import the rows of a file, and fail at one without a date."""

    def execute(self) -> None:
        super().execute()
        for rows in range(500, 3001, 500):
            time.sleep(0.5)  # Importing 500 rows would be here.
            self.report_state(ImportState("orders.csv", rows))
        raise ValueError("row 3001 has no date")


def build_orchestrator(address: str = ADDRESS) -> Orchestrator:
    """An orchestrator running both workloads, reachable on ``address``."""
    orchestrator = Orchestrator(
        Orchestrator.Config(run_mode=RunMode.DAEMON, command_zmq_address=address)
    )
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("processor", Processor, 3))
    orchestrator.apply(JobSpec("import-orders", ImportOrders))
    return orchestrator


if __name__ == "__main__":
    engine = build_orchestrator()
    print(f"Listening on {ADDRESS}. Ctrl+C to stop.")
    engine.join()
