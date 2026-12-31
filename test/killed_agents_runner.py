"""Kill every replica, then stop them: run by test_process_event.py.

A regression blocks the engine for good, so this runs in a process that the
test can time out.
"""

import multiprocessing
import os
import signal
import sys
import time

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseProcessAgent

REPLICAS = 5
KILL = getattr(signal, "SIGKILL", signal.SIGTERM)  # On Windows any signal kills.


class Waiter(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


def main(method: str, action: str) -> None:
    multiprocessing.set_start_method(method)
    orchestrator = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            run_mode=RunMode.DAEMON,
            max_workers=REPLICAS,
            agent_stop_timeout=5,
        )
    )
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("waiters", AgentTemplate(Waiter), REPLICAS))
    while orchestrator.workload("waiters").ready < REPLICAS:
        time.sleep(0.01)
    time.sleep(0.5)  # Let every agent reach the wait on its stop event.
    for agent in orchestrator.memory.agents:
        pid = agent.instance.pid
        assert pid is not None
        os.kill(pid, KILL)
    # Dead by now, and most likely not yet noticed by the runtime monitor.
    time.sleep(0.006)
    if action == "scale":
        orchestrator.scale("waiters", 0)
        time.sleep(0.2)
    print("survivors:", orchestrator.shutdown())


if __name__ == "__main__":
    main(*sys.argv[1:])
