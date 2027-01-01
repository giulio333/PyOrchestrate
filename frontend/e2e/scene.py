"""The orchestrator that the screenshots of the docs show, some minutes of its work.

``npm run screenshots`` starts it: ``python scene.py <zmq port>``. It writes
``ready`` once the scene is set, and runs until its standard input is closed.
``SCENE_SPEED=10`` plays it ten times as fast, to try the script.
"""

from dataclasses import dataclass
import json
import multiprocessing
import os
import sys
import threading
import time
from typing import Annotated
from urllib.request import Request, urlopen

from engine import Cleanup

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
    ServiceSpec,
)
from PyOrchestrate.client import request
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    PeriodicThreadAgent,
)
from PyOrchestrate.core.capabilities import CapabilityError, ServiceError, capability
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec

SPEED = float(os.environ.get("SCENE_SPEED", "1"))

# One release makes one sensor fail, whichever takes it.
LOSE_ONE = threading.Semaphore(0)


GATEWAY_PORT = 8001


@dataclass(frozen=True)
class CollectorState:
    """What a collector says of its work."""

    sent: Annotated[int, "Readings passed on"]
    missed: Annotated[int, "No sensor, or a full queue"]
    latest: float | None = None


class Collector(BaseProcessAgent):
    """Collects the readings of a floor."""

    class Config(BaseProcessAgent.Config):
        source: str = "floor-1"
        interval: float = 5.0

    config: Config

    def execute(self):
        """Pass the last reading on, at every interval."""
        super().execute()
        sent, missed, reading = 0, 0, None
        while not self.control_events.stop_event.wait(self.config.interval):
            try:
                reading = self.call_service("sensors", "reading", {})
                self.call_service("store", "save", {"reading": reading})
                sent += 1
            except CapabilityError:
                missed += 1  # The next time it may go better.
            self.report_state(CollectorState(sent, missed, reading))


class QueueFull(ServiceError):
    """Too many readings wait to be sent."""

    reason = "queue_full"


class Publisher(BaseThreadAgent):
    """Sends what was collected."""

    saved = 0

    def execute(self):
        """Wait to be stopped."""
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Take a reading to send", errors=[QueueFull])
    def save(self, reading: float | None) -> None:
        self.saved += 1
        if self.saved % 20 == 0:
            raise QueueFull("20 readings are waiting")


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
            if rows == 1_000_000:
                self.call_service("store", "save", {"reading": None})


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


def visit(engine: Orchestrator) -> None:
    """Ask for a reading from outside, over HTTP and as an AI assistant does."""
    body = json.dumps({"capability": "reading", "arguments": {}}).encode()
    headers = {"Content-Type": "application/json"}
    urlopen(Request(f"http://127.0.0.1:{GATEWAY_PORT}/readings", body, headers)).close()
    address = engine.config.command_zmq_address
    request(address, "invoke", ["sensors", "reading"], sender="mcp_server", timeout=5)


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
    engine.apply_service(ServiceSpec("sensors", "sensor"))
    engine.apply_service(ServiceSpec("store", "publisher"))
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
    at(640)
    visit(engine)
    at(660)
    settle(engine)


def main() -> None:
    route = RouteSpec(service="sensors", capabilities=("reading",), path="/readings")
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{int(sys.argv[1])}",
            allowed_commands={"console": "development"},
            max_workers=12,
            gateway=GatewayConfig(routes=(route,), port=GATEWAY_PORT),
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
