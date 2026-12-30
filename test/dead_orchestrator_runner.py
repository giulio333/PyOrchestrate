"""Run agents whose orchestrator is about to die: see test_dead_orchestrator.py.

Each agent leaves in the folder a file for each thing it does, `<agent>.<what>`.
"""

from dataclasses import dataclass
import multiprocessing
import os
from pathlib import Path
import signal
import sys
import time

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    LoopingProcessAgent,
    PeriodicProcessAgent,
    PoolProcessAgent,
)
from PyOrchestrate.core.messages import CapabilityResult
from PyOrchestrate.core.plugins.plugin_protocols import PluginProtocol

STOP_TIMEOUT = 6.0
"""Also the limit after which the test knows that an agent was ended by force."""


@dataclass
class State:
    text: str


class LastWord(PluginProtocol):
    """Says that the plugins of an agent were finalized."""

    def set_owner(self, owner) -> None:
        self.owner = owner

    def initialize(self) -> None:
        pass

    def finalize(self) -> None:
        self.owner.tell("finalized")


class Tells:
    """Says what happens to an agent, and tries every way to the orchestrator."""

    def tell(self, what: str, text: str = "") -> None:
        file = Path(os.environ["TOLD"], f"{self.name}.{what}")
        part = file.with_name(f"{file.name}.{os.getpid()}")
        part.write_text(text)
        part.rename(file)  # Whoever sees the file finds the text in it.

    def setup(self):
        super().setup()
        self.tell("pid", str(os.getpid()))

    def on_stop(self):
        super().on_stop()
        self.tell("on_stop")

    def on_close(self):
        super().on_close()
        # More than the line holds, for an orchestrator that is no longer there.
        self.send_message(CapabilityResult("no such call", bytes(5_000_000)))
        self.report_state(State("closing"))
        self.logger.info("closing")
        self.tell("closed")


class Waiting(Tells, BaseProcessAgent):
    class Plugin(BaseProcessAgent.Plugin):
        last_word = LastWord()

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Looping(Tells, LoopingProcessAgent):
    class Plugin(LoopingProcessAgent.Plugin):
        last_word = LastWord()

    def cycle(self):
        super().cycle()
        time.sleep(0.01)


class Periodic(Tells, PeriodicProcessAgent):
    class Config(PeriodicProcessAgent.Config):
        execution_interval = 60

    class Plugin(PeriodicProcessAgent.Plugin):
        last_word = LastWord()

    def runner(self):
        super().runner()


class Deaf(Tells, BaseProcessAgent):
    """Never looks at its stop event."""

    def execute(self):
        super().execute()
        while True:
            time.sleep(1)


class Pool(Tells, PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        execution_interval = 0.1
        workloads = [
            DeploymentSpec("waiting", AgentTemplate(Waiting), 1),
            DeploymentSpec("looping", AgentTemplate(Looping), 1),
        ]
        orchestrator_config = Orchestrator.Config(
            enable_command_interface=False, agent_stop_timeout=STOP_TIMEOUT
        )


class DeafPool(Tells, PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        execution_interval = 0.1
        workloads = [DeploymentSpec("deaf", AgentTemplate(Deaf), 1)]
        orchestrator_config = Orchestrator.Config(
            enable_command_interface=False, agent_stop_timeout=STOP_TIMEOUT
        )


CASES = {
    # The deaf one last: with a fork it has copies of what the others watch.
    "agents": (Waiting, Looping, Periodic, Deaf),
    "pool": (Pool,),
    "deaf pool": (DeafPool,),
}


def main(method: str, case: str, port: str) -> None:
    for number in (signal.SIGTERM, signal.SIGHUP):  # Ignored under nohup.
        signal.signal(number, signal.SIG_DFL)
    multiprocessing.set_start_method(method)
    if case == "no orchestrator":
        Waiting(name="waiting").start()
        time.sleep(600)
    orchestrator = Orchestrator(
        Orchestrator.Config(
            command_zmq_address=f"tcp://127.0.0.1:{port}",
            run_mode=RunMode.DAEMON,
            max_workers=4,
            agent_stop_timeout=STOP_TIMEOUT,
        )
    )
    orchestrator.start()
    for agent in CASES[case]:
        name = agent.__name__.lower()
        orchestrator.apply(DeploymentSpec(name, AgentTemplate(agent), 1))
        while orchestrator.workload(name).ready != 1:
            time.sleep(0.01)
    orchestrator.join()


if __name__ == "__main__":
    main(*sys.argv[1:])
