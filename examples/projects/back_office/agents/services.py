"""The agents that the others call: stock, fraud and notifications."""

import random

from PyOrchestrate.agent import BaseThreadAgent, ServiceError, capability
from PyOrchestrate.config import LoggerConfig


class OutOfStock(ServiceError):
    """There are fewer pieces than an order asks for."""

    reason = "out_of_stock"


class StockKeeper(BaseThreadAgent):
    """Sets pieces aside for the orders. Now and then there are not enough."""

    class Config(BaseThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")
        most_pieces: int = 45

    config: Config

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        self.wait_for_stop()

    @capability(
        description="Set pieces aside for an order. Returns the pieces left.",
        side_effects=True,
        errors=[OutOfStock],
    )
    def reserve(self, quantity: int) -> int:
        """Set pieces aside for an order.

        Args:
            quantity: Number of pieces wanted.

        Returns:
            The pieces left on the shelf.

        Raises:
            OutOfStock: If the shelf has fewer; its data tells how many.
        """
        shelf = random.randint(0, self.config.most_pieces)
        if shelf < quantity:
            raise OutOfStock(f"Only {shelf} left", data={"left": shelf})
        return shelf - quantity


class FraudScorer(BaseThreadAgent):
    """Gives each order a risk, from 0 to 100."""

    class Config(BaseThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")

    config: Config

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        self.wait_for_stop()

    @capability(description="The risk of an order of this amount, from 0 to 100.")
    def score(self, amount: int) -> int:
        """Tell how risky an order is.

        Args:
            amount: What the order costs, in euros.

        Returns:
            The risk, from 0 to 100.
        """
        return min(100, amount // 5)


class Notifier(BaseThreadAgent):
    """Writes to the customers."""

    class Config(BaseThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")

    config: Config

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        self.wait_for_stop()

    @capability(description="Write to a customer.", side_effects=True)
    def send(self, text: str) -> None:
        """Write to a customer.

        Args:
            text: What to say.
        """
        self.logger.info(f"Sent: {text}")
