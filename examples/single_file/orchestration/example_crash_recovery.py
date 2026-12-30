"""Demonstrate automatic replacement of a process that crashes once."""

import argparse
import multiprocessing
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from PyOrchestrate import DeploymentSpec, Orchestrator, RunMode
from PyOrchestrate.agent import BaseProcessAgent


class Worker(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        marker: Path

    config: Config

    def execute(self) -> None:
        if not self.wait_for_stop(1):
            if not self.config.marker.exists():
                self.config.marker.touch()
                print(
                    f"Worker PID {os.getpid()} simulating a crash (exit 7)", flush=True
                )
                os._exit(7)
        print(f"Worker PID {os.getpid()} serving after recovery", flush=True)
        self.wait_for_stop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5555, help="Local CLI port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    address = f"tcp://127.0.0.1:{args.port}"
    with TemporaryDirectory() as directory:
        config = Worker.Config(marker=Path(directory) / "crashed")
        # The block goes on until Ctrl+C or `pyorchestrate shutdown`.
        with Orchestrator(
            command_zmq_address=address,
            run_mode=RunMode.DAEMON,
            allowed_commands={
                "list_workloads",
                "workload_status",
                "history",
                "scale_workload",
                "shutdown",
            },
        ) as engine:
            engine.apply(DeploymentSpec("worker", Worker, config=config))
            print(f"CLI listening at {address}", flush=True)
        # Empty, unless an agent did not stop.
        survivors = engine.shutdown()
    if survivors:
        raise SystemExit(f"Demo shutdown failed: {survivors}")
    print("Shutdown complete.", flush=True)


if __name__ == "__main__":
    multiprocessing.set_start_method("spawn")
    main()
