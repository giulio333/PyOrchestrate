"""Retry a Job that fails, and watch how far it gets.

``max_attempts`` is the total number of attempts, the first one included. It
defaults to 1: without it a Job is not retried.

An attempt fails when the agent raises an exception or its process exits
unexpectedly. The next one starts 1, 2, 4, 8 and 16 seconds later, then every
30 seconds.

The agent says how far it got with ``self.report_progress``, from 0 to 100.
Every attempt starts again without a percentage.

Run ``uv run python examples/example_job_retry.py``: the first two attempts
fail halfway, the third one succeeds, after about fifteen seconds. With
``max_attempts=2`` it gives up. To see the percentage, start the web console
first, with ``uv run pyorchestrate-web`` in another terminal (it needs the
``web`` extra), and open http://127.0.0.1:8000.

The orchestrator stays up (``RunMode.DAEMON``), so you can look at the Job from
another terminal, with ``uv run pyorchestrate workload-status download``, and
stop it with ``uv run pyorchestrate shutdown``.
"""

from PyOrchestrate import JobSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseThreadAgent


class Download(BaseThreadAgent):
    """Lose the connection twice, halfway through."""

    class Config(BaseThreadAgent.Config):
        path: str = "./"

    def execute(self) -> None:
        """
        Try to download the file from the server, in ten pieces.
        """
        super().execute()
        self.logger.info(f"Attempt {self.runtime.attempt}")

        for piece in range(1, 11):
            # Downloading a piece would be here. Waiting on the stop event
            # keeps the Job quick to cancel.
            if self.control_events.stop_event.wait(0.5):
                return
            if piece == 6 and self.runtime.attempt < 3:
                raise ConnectionError("server unavailable")
            self.report_progress(piece * 10)

        self.logger.info("Downloaded")


def main() -> None:
    orchestrator = Orchestrator(Orchestrator.Config(run_mode=RunMode.DAEMON))
    orchestrator.start()
    orchestrator.apply(JobSpec("download", Download, max_attempts=3))
    orchestrator.join()


if __name__ == "__main__":
    main()
