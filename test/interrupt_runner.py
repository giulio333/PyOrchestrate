"""Run an agent until Ctrl+C: see test_interrupt.py.

What the main program does meanwhile is up to ``ending``:

- ``join`` waits in ``Orchestrator.join()``;
- ``loop`` waits in a loop of its own, and never shuts the orchestrator down;
- ``fall`` reaches the end of the script with the agents running.
"""

import multiprocessing
import signal
import subprocess
import sys
import time

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    PeriodicProcessAgent,
    PeriodicThreadAgent,
    PoolProcessAgent,
)


def say(line: str) -> None:
    print(line, flush=True)


class Process(PeriodicProcessAgent):
    class Config(PeriodicProcessAgent.Config):
        execution_interval = 60

    config: Config

    def runner(self) -> None:
        super().runner()
        say("running")

    def on_stop(self) -> None:
        super().on_stop()
        say("stopped")

    def on_close(self) -> None:
        super().on_close()
        say("closed")


class Thread(PeriodicThreadAgent):
    class Config(PeriodicThreadAgent.Config):
        execution_interval = 60

    config: Config

    def runner(self) -> None:
        super().runner()
        say("running")

    def on_stop(self) -> None:
        super().on_stop()
        say("stopped")

    def on_close(self) -> None:
        super().on_close()
        say("closed")


class Pool(PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        execution_interval = 0.1
        workloads = (DeploymentSpec("child", AgentTemplate(Process), 1),)

    config: Config


class Deaf(BaseProcessAgent):
    """Never looks at its stop event."""

    def execute(self) -> None:
        super().execute()
        say("running")
        while True:
            time.sleep(1)


class DeafPool(PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        execution_interval = 0.1
        workloads = (DeploymentSpec("child", AgentTemplate(Deaf), 1),)

    config: Config


class Launcher(BaseProcessAgent):
    """Starts another program and never ends it."""

    def execute(self) -> None:
        super().execute()
        subprocess.Popen(["sleep", "600"])
        say("running")
        self.control_events.stop_event.wait()


class Task(BaseProcessAgent):
    def execute(self) -> None:
        super().execute()
        time.sleep(1)
        say("done")


def main(method: str, agent: str, ending: str, stop_timeout: str, port: str) -> None:
    # Ignored in the background jobs of a shell, and inherited from there.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    multiprocessing.set_start_method(method)
    orchestrator = Orchestrator(
        Orchestrator.Config(
            command_zmq_address=f"tcp://127.0.0.1:{port}",
            agent_stop_timeout=float(stop_timeout),
        )
    )
    orchestrator.start()
    template = AgentTemplate(globals()[agent])
    if agent == "Task":
        orchestrator.apply(JobSpec("work", template))
    else:
        orchestrator.apply(DeploymentSpec("work", template, 1))
    if ending == "join":
        orchestrator.join()
        say("joined")
        return
    while ending == "loop":
        time.sleep(1)
    # Python waits at exit only for the agents that have started by then.
    while not orchestrator.workload("work").ready:
        time.sleep(0.01)


if __name__ == "__main__":
    main(*sys.argv[1:])
