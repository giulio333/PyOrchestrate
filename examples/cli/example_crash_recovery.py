"""Demonstrate a one-shot worker crash and recovery through the CLI."""

import argparse
import multiprocessing
import os

from PyOrchestrate.core.agent import BaseProcessAgent, PeriodicThreadAgent
from PyOrchestrate.core.orchestrator import Orchestrator, RunMode


class Producer(PeriodicThreadAgent):
    """Publish the latest sample to a counter shared with the worker."""

    def __init__(self, *, sample, **kwargs):
        super().__init__(**kwargs)
        self.sample = sample

    def runner(self) -> None:
        super().runner()
        with self.sample.get_lock():
            self.sample.value += 1


class Worker(BaseProcessAgent):
    """Read the latest sample and exit abruptly once per demo run."""

    def __init__(self, *, sample, crash_triggered, **kwargs):
        super().__init__(**kwargs)
        self.sample = sample
        self.crash_triggered = crash_triggered

    def execute(self) -> None:
        super().execute()
        last_sample = 0
        pid = os.getpid()
        while not self.control_events.stop_event.wait(0.25):
            sample = self.sample.value
            if sample >= 3 and not self.crash_triggered.is_set():
                # The next worker sees the flag. Exit outside any lock.
                self.crash_triggered.set()
                print(f"Worker PID {pid} simulating a crash (exit 7)", flush=True)
                os._exit(7)
            if sample > last_sample:
                last_sample = sample
                print(f"Worker PID {pid} processed sample {sample}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5555, help="Local CLI port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    address = f"tcp://127.0.0.1:{args.port}"
    sample = multiprocessing.Value("i", 0)
    crash_triggered = multiprocessing.Event()
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            enable_command_interface=True,
            command_zmq_address=address,
            run_mode=RunMode.DAEMON,
            allowed_commands={"ps", "history", "start", "shutdown"},
        )
    )
    worker = orchestrator.register_agent(
        Worker,
        "Worker",
        sample=sample,
        crash_triggered=crash_triggered,
    )
    producer = orchestrator.register_agent(Producer, "Producer", sample=sample)

    try:
        orchestrator.start()
        print(f"CLI listening at {address}", flush=True)
        orchestrator.join()
    except KeyboardInterrupt:
        pass
    finally:
        survivors = orchestrator.shutdown()

    if survivors or producer.is_alive() or worker.is_alive():
        raise SystemExit("Demo shutdown failed: agents still running")
    print("Shutdown complete: both agents stopped.", flush=True)


if __name__ == "__main__":
    # The orchestrator starts background threads before launching its agents.
    multiprocessing.set_start_method("spawn")
    main()
