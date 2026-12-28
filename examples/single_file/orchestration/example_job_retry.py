"""Retry a Job that fails, and watch how far it gets.

``max_attempts`` is the total number of attempts, the first one included. It
defaults to 1: without it a Job is not retried.

An attempt fails when the agent raises an exception or its process exits
unexpectedly. The next one starts 1, 2, 4, 8 and 16 seconds later, then every
30 seconds.

The agent says how far it got with ``self.report_progress``, from 0 to 100.

Run ``uv run python examples/single_file/orchestration/example_job_retry.py``: the first two attempts
fail at once, the third one downloads for ten seconds and succeeds. With
``max_attempts=2`` it gives up. To see the percentage, start the web console
first, with ``uv run pyorchestrate-web`` in another terminal (it needs the
``web`` extra), and open http://127.0.0.1:8000.

The orchestrator stays up (``RunMode.DAEMON``), so you can look at the Job from
another terminal, with ``uv run pyorchestrate workload-status download``, and
stop it with ``uv run pyorchestrate shutdown``.
"""

import time

from PyOrchestrate import JobSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseThreadAgent


class Download(BaseThreadAgent):
    """Fail twice, like a server that is not up yet."""

    class Config(BaseThreadAgent.Config):
        path: str = "./"

    def execute(self) -> None:
        """
        Try to download the file from the server, if possible.
        """
        super().execute()
        self.logger.info(f"Attempt {self.runtime.attempt}")

        if self.runtime.attempt < 3:
            raise ConnectionError("server unavailable")

        for piece in range(1, 11):
            time.sleep(1)  # Downloading a piece would be here.
            self.report_progress(piece * 10)

        self.logger.info("Downloaded")


def main() -> None:
    orchestrator = Orchestrator(Orchestrator.Config(run_mode=RunMode.DAEMON))
    orchestrator.start()
    orchestrator.apply(JobSpec("download", Download, max_attempts=3))
    orchestrator.join()


if __name__ == "__main__":
    main()
