"""The orchestrator that the screenshots of the docs show, some minutes of its work.

``npm run screenshots`` starts it: ``python scene.py <zmq port>``. It writes
``ready`` once the scene is set, and runs until its standard input is closed.
``SCENE_SPEED=10`` plays it ten times as fast, to try the script.
"""

import multiprocessing
import os
import sys
import threading
import time

from engine import Cleanup, Collector, Publisher

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
)
from PyOrchestrate.core.agent import BaseThreadAgent, PeriodicThreadAgent
from PyOrchestrate.core.capabilities import capability

SPEED = float(os.environ.get("SCENE_SPEED", "1"))

# One release makes one sensor fail, whichever takes it.
LOSE_ONE = threading.Semaphore(0)


class Sensor(PeriodicThreadAgent):
    """Reads the temperature of a room at every interval."""

    class Config(PeriodicThreadAgent.Config):
        channel: int = 4
        unit: str = "celsius"
        execution_interval: float = 0.1

    config: Config
    latest: float | None

    def setup(self):
        """Open the channel of the sensor."""
        super().setup()
        self.latest = None
        self.taken = 0

    def runner(self):
        """Take one reading, and keep it for whoever asks."""
        super().runner()
        if LOSE_ONE.acquire(blocking=False):
            raise RuntimeError("connection lost")
        self.latest = self.convert(294)
        self.taken += 1
        if self.taken % int(300 / SPEED) == 0:
            self.logger.info(f"Read {self.latest:.1f} °C, {self.taken} readings so far")

    def convert(self, kelvin: float) -> float:
        """Turn a reading into the unit of the configuration."""
        return kelvin - 273 if self.config.unit == "celsius" else kelvin

    @capability(description="The last reading, in the unit of the configuration")
    def reading(self) -> float | None:
        return self.latest


class Import(BaseThreadAgent):
    """Copies the files of the day."""

    seconds = 95.0

    def execute(self):
        """Take its time, then succeed."""
        super().execute()
        for part in range(1, 5):
            self.control_events.stop_event.wait(self.seconds / 4 / SPEED)
            self.logger.info(f"Part {part} of 4 is done")


class Report(Import):
    """Writes the report of the night."""

    seconds = 86.0


class Export(BaseThreadAgent):
    """Writes the archive of the month."""

    def setup(self):
        """Open the archive. Without super(), for the warning to show."""

    def execute(self):
        """Go on until it is stopped."""
        super().execute()
        self.logger.warning("The disk is 91% full: old archives are not removed")
        rows = 0
        while not self.control_events.stop_event.wait(20 / SPEED):
            rows += 5000
            self.logger.info(f"Archived {rows} rows")


def settle(engine: Orchestrator, seconds: float = 30) -> None:
    """Wait until every Deployment has its replicas ready, on its last template."""
    deadline = time.monotonic() + seconds
    while not all(
        item.ready == item.desired_replicas
        and [r.revision for r in item.instance_revisions] == [item.template_revision]
        for item in engine.workloads()
        if item.desired_replicas is not None
    ):
        if time.monotonic() > deadline:
            raise RuntimeError(f"not settled: {engine.workloads()}")
        time.sleep(0.1)


def play(engine: Orchestrator) -> None:
    """Deployments, a scale, a rollout, a failure and its retry, and four Jobs."""
    started = time.monotonic()

    def at(second: float) -> None:
        time.sleep(max(0.0, started + second / SPEED - time.monotonic()))

    def site(floor: str) -> None:
        engine.apply_config_map(ConfigMapSpec("site", {"source": floor}))

    def job(name: str, agent: type[BaseThreadAgent]) -> None:
        engine.apply(JobSpec(name, AgentTemplate(agent)))

    template = AgentTemplate(
        Collector, config_refs={"source": ConfigMapRef("site", "source")}
    )

    def collector(replicas: int) -> None:
        engine.apply(DeploymentSpec("collector", template, replicas))

    site("floor-2")
    collector(3)
    engine.apply(DeploymentSpec("publisher", AgentTemplate(Publisher), 1))
    engine.apply(DeploymentSpec("sensor", AgentTemplate(Sensor), 2))
    at(90)
    job("import", Import)
    # The scale before the rollout: after it, the page takes it for one.
    at(180)
    engine.scale("collector", 5)
    at(270)
    # Applied again the Deployment takes the new value, and a rollout moves to it.
    site("floor-3")
    collector(5)
    engine.rollout("collector")
    at(340)
    LOSE_ONE.release()
    at(470)
    job("nightly-report", Report)
    at(590)
    job("cleanup", Cleanup)
    at(610)
    job("export", Export)
    at(660)
    settle(engine)


def main() -> None:
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{int(sys.argv[1])}",
            max_workers=12,
        )
    )
    engine.start()
    try:
        play(engine)
        print("ready", flush=True)
        # As engine.py does, and for the same reason.
        while os.read(sys.stdin.fileno(), 1024):
            pass
    finally:
        engine.shutdown()


if __name__ == "__main__":
    multiprocessing.set_start_method("spawn")
    main()
