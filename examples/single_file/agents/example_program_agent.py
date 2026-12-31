"""Run a program that is not written in Python, with ``ProgramProcessAgent``.

``local`` sends three pings to this computer and succeeds. ``missing`` looks for a
host that does not exist: ``ping`` ends with an exit code other than 0, so the attempt
fails, and the Job tries a second time.

Run ``uv run python examples/single_file/agents/example_program_agent.py``. What
``ping`` prints is in the log, line by line. It uses the options of macOS and Linux:
on Windows write ``-n`` in the place of ``-c``.
"""

from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.agent import ProgramProcessAgent


class Ping(ProgramProcessAgent):
    """Send some pings to a host."""

    class Config(ProgramProcessAgent.Config):
        host: str = "127.0.0.1"
        count: int = 3

    config: Config

    def command(self) -> list[str]:
        """Return the program, then its arguments: no shell reads them."""
        return ["ping", "-c", str(self.config.count), self.config.host]


if __name__ == "__main__":
    with Orchestrator() as orchestrator:
        orchestrator.apply(JobSpec("local", Ping))
        orchestrator.apply(
            JobSpec(
                "missing",
                Ping,
                config=Ping.Config(host="no-such-host.invalid"),
                max_attempts=2,
            )
        )

    for name in ("local", "missing"):
        job = orchestrator.workload(name)
        print(name, job.result, f"attempts: {job.attempts_started}", job.reason)
