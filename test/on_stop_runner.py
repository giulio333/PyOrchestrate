"""Send from the ``on_stop()`` of a process agent: see test_on_stop_messages.py.

``on_stop()`` runs in this process, and sends for as long as the agent, in its own,
writes a large answer.
"""

import multiprocessing
import os
from pathlib import Path
import sys
from threading import Event, Thread
import time

from loguru import logger

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    Orchestrator,
    RunMode,
    ServiceSpec,
)
from PyOrchestrate.core.agent import BaseProcessAgent
from PyOrchestrate.core.capabilities import CapabilityError, capability
from PyOrchestrate.core.messages import Heartbeat
from PyOrchestrate.core.utilities.event import OrchestratorEvent
from submitting import invoke  # this file runs as a script

PATIENCE = 20
SIZE = 20_000_000
answered = Event()
"""Set, in the process of the orchestrator, once the answer has arrived."""
refused: list[int] = []
"""The code of the error of a Service call made in ``on_stop()``."""


def wait_until(condition) -> None:
    deadline = time.monotonic() + PATIENCE
    while not condition():
        if time.monotonic() >= deadline:
            raise TimeoutError("condition did not become true")
        time.sleep(0.005)


class Report(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        stopping: Path
        """Made by ``on_stop()`` when it starts."""

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    def on_stop(self):
        super().on_stop()
        self.config.stopping.touch()
        deadline = time.monotonic() + PATIENCE
        percent = 0
        while not answered.wait(0.001) and time.monotonic() < deadline:
            self.send_message(Heartbeat())
            percent = (percent + 1) % 101
            self.report_progress(percent)
        try:
            self.call_service("report", "download", {})
        except CapabilityError as error:
            refused.append(error.code)

    @capability(description="A large answer", timeout=PATIENCE)
    def download(self) -> str:
        wait_until(self.config.stopping.exists)
        return "x" * SIZE


def download(engine: Orchestrator, answers: list[str]) -> None:
    try:
        text = invoke(engine, "report", "download", timeout=PATIENCE)
        answers.append(f"{len(text)} characters")
    except Exception as error:
        answers.append(f"{type(error).__name__}: {error}")
    finally:
        answered.set()


def main(method: str, folder: str) -> None:
    multiprocessing.set_start_method(method)
    engine = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            run_mode=RunMode.DAEMON,
            agent_stop_timeout=PATIENCE,
        )
    )
    written: list[str] = []
    logger.add(lambda message: written.append(message.record["message"]), level=0)
    engine.start()
    engine.apply_service(ServiceSpec("report", "report"))
    config = Report.Config(stopping=Path(folder) / "stopping")
    engine.apply(DeploymentSpec("report", AgentTemplate(Report, config), 1))
    wait_until(lambda: engine.workload("report").ready == 1)

    answers: list[str] = []
    caller = Thread(target=download, args=(engine, answers))
    caller.start()
    wait_until(lambda: engine.capability_broker._executing)
    engine.scale("report", 0)
    caller.join()
    wait_until(lambda: engine.memory.get_agent("report") is None)

    heartbeat = OrchestratorEvent.AGENT_HEARTBEAT.value
    heard = engine.event_bus.get_history(event_type=heartbeat)
    engine.shutdown()
    dropped = [line for line in written if "on_stop()" in line]
    report = [
        f"answer: {answers[0]}",
        f"unreadable: {sum('Unreadable' in line for line in written)}",
        f"heartbeats: {len(heard)}",
        f"service call: {refused}",
        *dropped,
    ]
    os.write(1, ("\n".join(report) + "\n").encode())


if __name__ == "__main__":
    main(*sys.argv[1:])
