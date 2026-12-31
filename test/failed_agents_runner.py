"""End process agents in every way: run by test_attempt_outcomes.py.

What they write goes to the stderr of the program, which only a process of its own
gives in full: that of the agents and that of the orchestrator.
"""

import os
import signal
import time
from collections.abc import Callable

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator, RunMode
from PyOrchestrate.agent import BaseProcessAgent
from PyOrchestrate.utilities.logguru import LoggerFactory

KILL = getattr(signal, "SIGKILL", signal.SIGTERM)  # On Windows any signal kills.


class Killed(BaseProcessAgent):
    def execute(self) -> None:
        os.kill(os.getpid(), KILL)


class Exits(BaseProcessAgent):
    def execute(self) -> None:
        os._exit(7)


class ExitsFromPython(BaseProcessAgent):
    def execute(self) -> None:
        raise SystemExit(3)


class Raises(BaseProcessAgent):
    def execute(self) -> None:
        raise ValueError("bad value")


class NeverStarts(BaseProcessAgent):
    def _handle_start(self) -> None:
        time.sleep(600)

    def execute(self) -> None:
        pass


class Waits(BaseProcessAgent):
    def execute(self) -> None:
        self.control_events.stop_event.wait()


class IgnoresTheStop(BaseProcessAgent):
    def execute(self) -> None:
        time.sleep(600)


def until(reached: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 40
    while not reached():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def orchestrator(**options: float) -> Orchestrator:
    config = Orchestrator.Config(
        run_mode=RunMode.DAEMON,
        enable_command_interface=False,
        max_workers=10,
        agent_stop_timeout=0.5,
        **options,
    )
    return Orchestrator(config)


def main() -> None:
    LoggerFactory.set_defaults(to_file=False)
    # Its limit is for this agent alone: another could be late on a busy computer.
    hurried = orchestrator(agent_start_timeout=0.5)
    engine = orchestrator()
    with hurried, engine:
        end_them_all(hurried, engine)
        assert not engine.shutdown() and not hurried.shutdown()
    print("done")


def end_them_all(hurried: Orchestrator, engine: Orchestrator) -> None:
    hurried.apply(JobSpec("never-starts", NeverStarts))
    failing = {
        "killed": Killed,
        "exits": Exits,
        "exits-from-python": ExitsFromPython,
        "raises": Raises,
    }
    for name, agent in failing.items():
        engine.apply(JobSpec(name, agent))
    engine.apply(DeploymentSpec("scaled", Waits))
    engine.apply(DeploymentSpec("removed", IgnoresTheStop))
    engine.apply(JobSpec("cancelled", Waits))
    stopped = ("scaled", "removed", "cancelled")
    until(lambda: all(engine.workload(name).ready == 1 for name in stopped))
    engine.scale("scaled", 0)
    engine.cancel("cancelled")
    engine.remove("removed")
    until(lambda: not engine.workload("scaled").instance_revisions)
    until(lambda: engine.workload("cancelled").result is not None)
    # It has the time to stop, and is then terminated.
    until(lambda: "removed" not in [item.name for item in engine.workloads()])
    for name in failing:
        engine.wait(name, 40)
    hurried.wait("never-starts", 40)


if __name__ == "__main__":
    main()
