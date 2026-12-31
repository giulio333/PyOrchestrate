"""
Example demonstrating ZeroMQ Push/Pull pattern for distributed task processing.

This example shows how to use the ZeroMQPushPull class to create a distributed
processing pipeline with multiple workers.

The Push/Pull pattern is useful for:
- Distributing tasks to workers (load balancing)
- Creating data processing pipelines
- Asynchronous task distribution

Run multiple instances of this script with --worker to create multiple workers.
"""

import time

from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.agent import ConsumerProcessAgent, PeriodicProcessAgent
from PyOrchestrate.plugins import SocketType, ZeroMQPushPull


class PushAgent(PeriodicProcessAgent):
    """Agent that pushes tasks to workers using ZeroMQ PUSH socket."""

    class Config(PeriodicProcessAgent.Config):
        """Configuration for the PushAgent."""

        limit = 20
        execution_interval = 0.1  # 1 second between tasks
        counter: int = 1
        num_workers: int = 3  # Number of workers to terminate

    class Plugin(PeriodicProcessAgent.Plugin):
        """Plugin for the PushAgent."""

        zmq = ZeroMQPushPull("tcp://*:5560", SocketType.PUSH)

    config: Config
    plugin: Plugin

    def runner(self):
        task = f"Task {self.config.counter}"
        self.logger.info(f"Pushing task: {task}")
        self.plugin.zmq.send(task.encode())
        self.config.counter += 1

    def on_close(self):
        # Send one END message per worker
        self.logger.info(
            f"Sending termination signal to {self.config.num_workers} workers"
        )
        for i in range(self.config.num_workers):
            self.logger.debug(f"Sending END signal {i+1}/{self.config.num_workers}")
            self.plugin.zmq.send(b"END")


class PullAgent(ConsumerProcessAgent[bytes]):
    """Agent that pulls and processes tasks using ZeroMQ PULL socket."""

    class Config(ConsumerProcessAgent.Config):
        """Configuration for the PullAgent."""

        worker_id: int = 1
        processing_weight: float = 1  # Simulated processing time

    class Plugin(ConsumerProcessAgent.Plugin):
        """Plugin for the PullAgent."""

        zmq = ZeroMQPushPull("tcp://localhost:5560", SocketType.PULL)

    config: Config
    plugin: Plugin

    def receive(self, timeout):
        return self.plugin.zmq.recv(timeout=timeout)

    def handle(self, message):
        self.logger.info(f"Worker {self.config.worker_id} received: {message.decode()}")

        if message == b"END":
            self.logger.info(
                f"Worker {self.config.worker_id} received termination signal"
            )
            self.stop()
            return

        time.sleep(self.config.processing_weight)


if __name__ == "__main__":
    with Orchestrator() as orchestrator:
        # Register push agent (producer)
        orchestrator.apply(JobSpec("PushAgent", PushAgent))

        # Register multiple pull agents (workers)
        for worker_id in range(1, 4):  # Create 3 workers
            orchestrator.apply(
                JobSpec(
                    f"PullAgent_{worker_id}",
                    PullAgent,
                    config=PullAgent.Config(
                        worker_id=worker_id, processing_weight=worker_id
                    ),
                )
            )
