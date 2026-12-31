"""The agents that go through a queue, and one that keeps failing."""

import random
from dataclasses import dataclass
from typing import Annotated, Literal

from PyOrchestrate.agent import (
    BaseThreadAgent,
    CapabilityError,
    PeriodicThreadAgent,
    ServiceError,
    capability,
)
from PyOrchestrate.config import LoggerConfig


@dataclass(frozen=True)
class QueueState:
    """What each replica reports of its work."""

    waiting: Annotated[int, "Messages still in the queue"]
    handled: int
    phase: Literal["idle", "busy"]


class QueueWorker(PeriodicThreadAgent):
    """Takes messages from a simulated queue, a batch every five seconds."""

    class Config(PeriodicThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")
        execution_interval: float = 5.0
        limit: int = -1
        queue: str = "default"
        batch_size: int = 50

    config: Config

    def setup(self) -> None:
        """Find some messages in the queue."""
        self.waiting = random.randint(0, 90)
        self.handled = 0

    def runner(self) -> None:
        """Handle one batch, while new messages arrive."""
        batch = min(self.waiting, self.config.batch_size)
        self.waiting += random.randint(0, 60) - batch
        self.handled += batch
        self.logger.info(f"Handled {batch} messages of {self.config.queue}")
        self.report_state(
            QueueState(self.waiting, self.handled, "busy" if batch else "idle")
        )

    @capability(description="How many messages wait in the queue of a replica.")
    def pending(self) -> int:
        """Tell how many messages wait.

        Returns:
            The messages in the queue of the replica that answers.
        """
        return self.waiting


class OrderIntake(QueueWorker):
    """Receives the orders: it asks for their risk, then for the pieces."""

    class Config(QueueWorker.Config):
        queue: str = "orders"

    config: Config

    def runner(self) -> None:
        """Handle a batch, and check one order of it."""
        super().runner()
        quantity = random.randint(1, 9)
        try:
            risk = self.call_service("fraud", "score", {"amount": quantity * 40})
            self.call_service("stock", "reserve", {"quantity": quantity})
        except ServiceError as error:
            # Expected, so it is before CapabilityError, that has the others too.
            self.logger.warning(f"Order put aside, {error.reason}: {error}")
        except CapabilityError as error:
            if not self.stopping:
                self.logger.error(f"Order not checked: {error}")
        else:
            self.logger.info(f"Order of {quantity} accepted, risk {risk}")


class PaymentWebhook(QueueWorker):
    """Tells the customers that their payment has arrived."""

    class Config(QueueWorker.Config):
        queue: str = "payments"

    config: Config

    def runner(self) -> None:
        """Handle a batch, and write to one of the customers."""
        super().runner()
        try:
            self.call_service("notifications", "send", {"text": "Payment received"})
        except CapabilityError as error:
            if not self.stopping:
                self.logger.error(f"Customer not told: {error}")


class AuditWriter(QueueWorker):
    """Watches the queue of a Service that only its configuration names.

    Nothing in the code says which one, so the Map learns of the call when it is made.
    """

    class Config(QueueWorker.Config):
        queue: str = "audit"
        watched_service: str = "search"

    config: Config

    def runner(self) -> None:
        """Handle a batch, and write down how long the other queue is."""
        super().runner()
        service = self.config.watched_service
        try:
            waiting = self.call_service(service, "pending", {})
        except CapabilityError as error:
            if not self.stopping:
                self.logger.error(f"{service} not read: {error}")
        else:
            self.logger.info(f"{service} has {waiting} messages waiting")


class GeoLookup(BaseThreadAgent):
    """Loses its database again and again, so it never lasts long."""

    class Config(BaseThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")
        shortest: float = 10.0
        longest: float = 30.0

    config: Config

    def execute(self) -> None:
        """Work for a while, then fail.

        Raises:
            ConnectionError: Always, unless the agent is asked to stop before.
        """
        seconds = random.uniform(self.config.shortest, self.config.longest)
        if not self.wait_for_stop(seconds):
            raise ConnectionError("The geo database refused the connection")
