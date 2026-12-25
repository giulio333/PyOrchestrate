"""Let an agent die while it writes to the orchestrator: see test_dead_writer.py.

A regression blocks the agents that come next for good. The runner gives up on
them and lets the shutdown terminate them.
"""

import multiprocessing
import os
import struct
import sys
from threading import Thread
import time

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
    ServiceSpec,
)
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.utilities.event import AgentEvent, OrchestratorEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from submitting import invoke  # this file runs as a script

PATIENCE = 8


class HoldsTheLock(BaseProcessAgent):
    """Dies with the lock of its channel taken."""

    def execute(self):
        super().execute()
        self.msg_channel._lock.acquire()
        os._exit(7)


class LeavesHalfAMessage(BaseProcessAgent):
    """Dies as if it had written only the start of a message."""

    def execute(self):
        super().execute()
        time.sleep(0.3)  # Let the thread that writes finish what it has.
        os.write(
            self.msg_channel._connection.fileno(),
            struct.pack("!Q", 1_000_000) + b"half",
        )
        os._exit(7)


class DiesWriting(BaseProcessAgent):
    """Dies for real in the middle of a message larger than the pipe."""

    def execute(self):
        super().execute()
        for _ in range(200):
            message = ServiceMessage.create_status(
                self.name, "success", AgentEvent.AGENT_HEARTBEAT.value
            )
            message.payload["padding"] = bytes(4_000_000)
            self.send_message(message)
        time.sleep(0.05)
        os._exit(7)


class Answering(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Double a number")
    def double(self, number: int) -> int:
        return number * 2


class ProcessTask(BaseProcessAgent):
    def execute(self):
        super().execute()


class ThreadTask(BaseThreadAgent):
    def execute(self):
        super().execute()


def wait_until(condition) -> bool:
    deadline = time.monotonic() + PATIENCE
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    return condition()


def ends(engine: Orchestrator, name: str, agent) -> OutcomeKind | None:
    engine.apply(JobSpec(name, AgentTemplate(agent)))
    wait_until(lambda: engine.workload(name).result is not None)
    return engine.workload(name).result


def exit_code(engine: Orchestrator, name: str) -> str | None:
    """Tell the death that was asked for from an exception of the agent."""
    failed = OrchestratorEvent.AGENT_ERROR.value
    events = engine.event_bus.get_history(agent_name=name, event_type=failed)
    return events[0].data.get("exit_code") if events else None


def is_ready_in_history(engine: Orchestrator, name: str) -> bool:
    ready = OrchestratorEvent.AGENT_READY.value
    return wait_until(
        lambda: any(
            (event.agent or "").startswith(name)
            for event in engine.event_bus.get_history(event_type=ready)
        )
    )


CASES = {
    case.__name__: case for case in (HoldsTheLock, LeavesHalfAMessage, DiesWriting)
}


def main(method: str, case: str) -> None:
    multiprocessing.set_start_method(method)
    engine = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            run_mode=RunMode.DAEMON,
            max_workers=4,
            agent_stop_timeout=2,
        )
    )
    engine.start()
    engine.apply_service(ServiceSpec("running", "running"))
    engine.apply(DeploymentSpec("running", AgentTemplate(Answering), 1))
    assert wait_until(lambda: engine.workload("running").ready == 1)

    report = [f"dead: {ends(engine, 'dead', CASES[case])}"]
    report.append(f"exit code: {exit_code(engine, 'dead')}")
    for agent in (ProcessTask, ThreadTask):
        name = agent.__name__.lower()
        report.append(f"{name}: {ends(engine, name, agent)}")
        report.append(f"{name} ready: {is_ready_in_history(engine, name)}")
    try:
        answer = invoke(
            engine,
            "running",
            "double",
            {"number": 21},
            allow_side_effects=False,
            timeout=5,
        )
    except Exception as error:
        answer = f"{type(error).__name__}: {error}"
    report.append(f"answer: {answer}")
    shutdown = Thread(target=engine.shutdown, daemon=True)
    shutdown.start()
    shutdown.join(PATIENCE)
    report.append(f"shut down: {not shutdown.is_alive()}")
    os.write(1, ("\n".join(report) + "\n").encode())
    os._exit(0)


if __name__ == "__main__":
    main(*sys.argv[1:])
