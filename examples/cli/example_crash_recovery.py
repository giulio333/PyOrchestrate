"""Demonstrate automatic replacement of a process that crashes once."""

import argparse
import multiprocessing
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseProcessAgent


class Worker(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        marker: Path

    config: Config

    def execute(self) -> None:
        super().execute()
        if not self.control_events.stop_event.wait(1):
            if not self.config.marker.exists():
                self.config.marker.touch()
                print(
                    f"Worker PID {os.getpid()} simulating a crash (exit 7)", flush=True
                )
                os._exit(7)
        print(f"Worker PID {os.getpid()} serving after recovery", flush=True)
        self.control_events.stop_event.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5555, help="Local CLI port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    address = f"tcp://127.0.0.1:{args.port}"
    with TemporaryDirectory() as directory:
        engine = Orchestrator(
            Orchestrator.Config(
                command_zmq_address=address,
                run_mode=RunMode.DAEMON,
                allowed_commands={
                    "list_workloads",
                    "workload_status",
                    "history",
                    "scale_workload",
                    "shutdown",
                },
            )
        )
        try:
            engine.start()
            config = Worker.Config(marker=Path(directory) / "crashed")
            engine.apply(DeploymentSpec("worker", AgentTemplate(Worker, config), 1))
            print(f"CLI listening at {address}", flush=True)
            engine.join()
        except KeyboardInterrupt:
            pass
        finally:
            survivors = engine.shutdown()
    if survivors:
        raise SystemExit(f"Demo shutdown failed: {survivors}")
    print("Shutdown complete.", flush=True)


if __name__ == "__main__":
    multiprocessing.set_start_method("spawn")
    main()
