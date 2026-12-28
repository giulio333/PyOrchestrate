"""The checkout: it turns what a customer asks for into a sale."""

from PyOrchestrate.agent import BaseThreadAgent, capability
from PyOrchestrate.config import LoggerConfig

from agents.warehouse import OutOfStock


class Checkout(BaseThreadAgent):
    """Takes the pieces of an order from the warehouse and prices them."""

    class Config(BaseThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")
        price: int = 10

    config: Config

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        super().execute()
        self.control_events.stop_event.wait()

    @capability(
        description=(
            "Sell pieces: take them from the warehouse stock. Returns the amount "
            "to pay, in euros."
        ),
        side_effects=True,
        errors=[OutOfStock],
    )
    def place_order(self, quantity: int) -> int:
        """Sell pieces of the product.

        The error of the warehouse is not caught here, so it reaches whoever
        placed the order as it is.

        Args:
            quantity: Number of pieces wanted.

        Returns:
            The amount to pay, in euros.

        Raises:
            ServiceError: `OutOfStock`, raised by the warehouse.
            CapabilityError: If the warehouse cannot be called or fails.
        """
        self.call_service(
            "warehouse",
            "take_stock",
            {"quantity": quantity},
            allow_side_effects=True,
        )
        return quantity * self.config.price
