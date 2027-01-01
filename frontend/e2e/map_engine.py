"""The orchestrator behind the tests of the Map: agents that call each other on request.

``python map_engine.py <zmq port> [--commands <names>] [--no-gateway]`` runs until its
standard input is closed, and obeys what it reads there, one command a line.
"""

import argparse
import multiprocessing
import os
import queue
import socket
import sys
import time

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
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import ServiceError, capability
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec

# What each caller is to do next: one entry, one call.
ASKED: dict[str, queue.SimpleQueue[int]] = {
    "collector": queue.SimpleQueue(),
    "lost": queue.SimpleQueue(),
    "relay": queue.SimpleQueue(),
}


class Waiting(BaseThreadAgent):
    """Does nothing until it is stopped."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Full(ServiceError):
    """There is no room for a reading that large."""

    reason = "store_full"


class Publisher(Waiting):
    """Keeps what it is given."""

    @capability(description="Keep a reading", side_effects=False, errors=[Full])
    def save(self, value: int = 0) -> int:
        if value < 0:
            raise RuntimeError("Less than nothing")
        if value > 100:
            raise Full("At most 100", data={"most": 100})
        return value


class ReportWorker(Waiting):
    """Writes reports."""

    @capability(description="Write the summary of a day", side_effects=False)
    def summarize(self) -> str:
        return "done"


class OnRequest(BaseThreadAgent):
    """Calls a Service each time the test asks for it."""

    asked = "collector"

    def execute(self):
        super().execute()
        while not self.control_events.stop_event.is_set():
            try:
                value = ASKED[self.asked].get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                self.call(value)
            except Exception as error:
                self.logger.warning(f"Refused: {error}")

    def call(self, value: int) -> None:
        raise NotImplementedError


class Collector(OnRequest):
    """Saves what it collects."""

    class Config(OnRequest.Config):
        source: str = "floor-1"

    config: Config

    def call(self, value: int) -> None:
        self.call_service("store", "save", {"value": value})


class Lost(OnRequest):
    """Calls a Service that nobody has registered."""

    asked = "lost"

    def call(self, value: int) -> None:
        self.call_service("archive", "save", {"value": value})


def ask(agent: BaseThreadAgent, service: str) -> None:
    """Outside every agent: nobody finds this call by reading the class."""
    agent.call_service(service, "save", {})


class Relay(OnRequest):
    """Calls ``store``, or with 0 a Service that nobody has registered."""

    asked = "relay"

    def call(self, value: int) -> None:
        ask(self, "store" if value else "ledger")


class Nightly(BaseThreadAgent):
    """Would ask for a summary, on a day that never comes."""

    def execute(self):
        super().execute()
        if self.config is None:
            self.call_service("reports", "summarize", {})


class Talker(Waiting):
    """Has so much to say that it takes more than a line."""

    def on_stop(self):
        super().on_stop()
        self.call_service("first-of-the-services-with-a-very-long-name", "save", {})
        self.call_service("second-of-the-services-with-a-very-long-name", "save", {})
        for name in ("one", "two"):
            self.call_service(name, "save", {})
        self.call_service("third-of-the-services-with-a-very-long-name", "save", {})


ODD = ("a/b <i>x</i>", "e" * 120)


def add_workloads(engine: Orchestrator) -> None:
    engine.apply_config_map(ConfigMapSpec("site", {"source": "floor-2"}))
    engine.apply(DeploymentSpec("publisher", AgentTemplate(Publisher), 1))
    engine.apply(DeploymentSpec("workers", AgentTemplate(ReportWorker), 3))
    engine.apply_service(ServiceSpec("store", "publisher"))
    engine.apply_service(ServiceSpec("reports", "workers"))
    refs = {"source": ConfigMapRef("site", "source")}
    engine.apply(
        DeploymentSpec("collector", AgentTemplate(Collector, config_refs=refs), 2)
    )
    engine.apply(DeploymentSpec("lost", AgentTemplate(Lost), 1))
    engine.apply(JobSpec("nightly", AgentTemplate(Nightly)))


def add_unconnected(engine: Orchestrator) -> None:
    """What has no Service, no ConfigMap and no call in its code."""
    engine.apply_config_map(ConfigMapSpec("spare", {"source": "floor-3"}))
    engine.apply(JobSpec("tidy", AgentTemplate(Waiting)))
    engine.apply(DeploymentSpec("relay", AgentTemplate(Relay), 1))
    engine.apply(DeploymentSpec("idle", AgentTemplate(Publisher), 1))


def obey(engine: Orchestrator, line: str) -> None:
    """Do one of ``call <name> [value]``, ``fail <client>``, ``invoke <client>``, ``register-archive``,
    ``remove <name>``, ``many``, ``talker``, ``odd-names`` and ``unconnected``.
    """
    command, _, name = line.partition(" ")
    if command == "call":
        name, _, value = name.partition(" ")
        ASKED[name].put(int(value or 1))
    elif command == "fail":
        address = engine.config.command_zmq_address
        call = ["store", "save", {"value": -1}]
        request(address, "invoke", call, sender=name, timeout=5)
    elif command == "invoke":
        address = engine.config.command_zmq_address
        request(address, "invoke", ["store", "save"], sender=name, timeout=5)
    elif command == "register-archive":
        engine.apply_service(ServiceSpec("archive", "publisher"))
    elif command == "remove":
        engine.remove(name)
    elif command == "many":
        for number in range(60):
            engine.apply(
                DeploymentSpec(f"many-{number:02}", AgentTemplate(Collector), 0)
            )
    elif command == "unconnected":
        add_unconnected(engine)
    elif command == "talker":
        engine.apply(DeploymentSpec("talker", AgentTemplate(Talker), 0))
    elif command == "odd-names":
        for odd in ODD:
            engine.apply(DeploymentSpec(odd, AgentTemplate(Publisher), 1))
            engine.apply_service(ServiceSpec(odd, odd))


def free_port() -> int:
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("--commands", help="what the console may do, with commas")
    parser.add_argument("--no-gateway", action="store_true")
    args = parser.parse_args()
    route = RouteSpec(service="reports", capabilities=("summarize",), path="/reports")
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            command_zmq_address=f"tcp://127.0.0.1:{args.port}",
            max_workers=20,
            allowed_commands={
                "console": (
                    set(args.commands.split(",")) if args.commands else "development"
                )
            },
            gateway=(
                None
                if args.no_gateway
                else GatewayConfig(routes=(route,), port=free_port())
            ),
        )
    )
    engine.start()
    try:
        add_workloads(engine)
        # As engine.py does, and for the same reason.
        while received := os.read(sys.stdin.fileno(), 1024):
            for line in received.decode().splitlines():
                obey(engine, line)
                time.sleep(0.01)
    finally:
        engine.shutdown()


if __name__ == "__main__":
    multiprocessing.set_start_method("spawn")
    main()
