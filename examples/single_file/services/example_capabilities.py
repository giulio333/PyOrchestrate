"""
Agent capabilities: two agents an AI client can combine without anyone wiring
them together.

``sensors`` measures the soil moisture of two garden zones every second;
``valve`` waters a zone on request. Neither agent knows the other: they only
share the simulated garden below, as real agents would share the hardware.

Run the script, then, from another terminal::

    pyorchestrate capabilities
    pyorchestrate invoke sensors moisture
    pyorchestrate invoke valve open --args '{"zone": "B", "seconds": 5}'
    pyorchestrate invoke sensors moisture

or register the MCP server with an AI client (Claude Code, Claude Desktop)::

    pyorchestrate-mcp --address tcp://127.0.0.1:5555 --allow-control

and ask it: "Zone B looks dry. Check it and water it if needed." The client
sees ``sensors__moisture`` and ``valve__open`` as tools, and asks you before
calling ``valve__open``, which is declared with side effects.

Stop the script with Ctrl+C.
"""

import threading
import time

from PyOrchestrate import DeploymentSpec, ServiceSpec
from PyOrchestrate.core.agent import LoopingThreadAgent, PeriodicThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator import Orchestrator, RunMode

ADDRESS = "tcp://127.0.0.1:5555"


class Garden:
    """Simulated hardware: the soil moisture of each zone, in percent."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._moisture = {"A": 41.0, "B": 18.0}

    def read(self) -> dict[str, float]:
        with self._lock:
            return dict(self._moisture)

    def dry_out(self) -> None:
        with self._lock:
            for zone, value in self._moisture.items():
                self._moisture[zone] = max(0.0, value - 0.1)

    def water(self, zone: str) -> None:
        with self._lock:
            self._moisture[zone] = min(100.0, self._moisture[zone] + 2.0)


GARDEN = Garden()


class Sensors(PeriodicThreadAgent):
    """Samples the garden once a second."""

    class Config(PeriodicThreadAgent.Config):
        execution_interval: float = 1.0

    config: Config

    def runner(self) -> None:
        super().runner()
        GARDEN.dry_out()

    @capability(description="Current soil moisture per garden zone, in percent.")
    def moisture(self) -> dict[str, float]:
        # Runs in the agent's capability thread, concurrently with `runner`:
        # `Garden` guards its state with a lock.
        return GARDEN.read()


class Valve(LoopingThreadAgent):
    """Keeps the requested zones watered until their time runs out."""

    def setup(self) -> None:
        super().setup()
        self._lock = threading.Lock()
        self._open_until: dict[str, float] = {}

    def cycle(self) -> None:
        super().cycle()
        now = time.time()
        with self._lock:
            zones = [zone for zone, until in self._open_until.items() if until > now]
        for zone in zones:
            GARDEN.water(zone)
        time.sleep(0.5)

    @capability(
        description=(
            "Opens the irrigation valve of a garden zone ('A' or 'B') for the "
            "given number of seconds."
        ),
        side_effects=True,
        timeout=5.0,
    )
    def open(self, zone: str, seconds: int) -> str:
        if zone not in ("A", "B"):
            raise ValueError(f"Unknown zone {zone!r}: use 'A' or 'B'")
        with self._lock:
            self._open_until[zone] = time.time() + seconds
        return f"Valve of zone {zone} open for {seconds} s"


def build_orchestrator(address: str = ADDRESS) -> Orchestrator:
    """An orchestrator running both agents, reachable on ``address``."""
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=address,
            # The default (None) allows every command, `invoke-control`
            # included, so `valve.open` can be called. A preset such as
            # "production" would allow only capabilities without side effects.
            allowed_commands=None,
        ),
        name="garden",
    )
    orchestrator.start()
    # Clients call a Service, and the orchestrator picks a replica that is free.
    orchestrator.apply_service(ServiceSpec("sensors", workload="sensors"))
    orchestrator.apply_service(ServiceSpec("valve", workload="valve"))
    orchestrator.apply(DeploymentSpec("sensors", Sensors, 1))
    orchestrator.apply(DeploymentSpec("valve", Valve, 1))
    return orchestrator


if __name__ == "__main__":
    garden = build_orchestrator()
    garden.start()
    print(f"Garden orchestrator listening on {ADDRESS}. Ctrl+C to stop.")
    garden.join()
