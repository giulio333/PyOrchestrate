"""The warehouse: it holds the pieces of the one product the shop sells."""

from PyOrchestrate.agent import BaseThreadAgent, ServiceError, capability
from PyOrchestrate.config import LoggerConfig


class OutOfStock(ServiceError):
    """There are fewer pieces in the warehouse than asked."""

    reason = "out_of_stock"


class Warehouse(BaseThreadAgent):
    """Counts the pieces in stock, so it must run as a single replica."""

    class Config(BaseThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")
        initial_stock: int = 100

    config: Config

    def setup(self) -> None:
        """Open with the initial stock on the shelves."""
        super().setup()
        self.stock = self.config.initial_stock

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        super().execute()
        self.control_events.stop_event.wait()

    @capability(
        description=(
            "Remove pieces from the stock for an order. Returns the pieces left. "
            "Takes nothing when there are fewer than asked."
        ),
        side_effects=True,
        errors=[OutOfStock],
    )
    def take_stock(self, quantity: int) -> int:
        """Take pieces for an order, if there are enough.

        Args:
            quantity: Number of pieces wanted.

        Returns:
            The pieces left in stock.

        Raises:
            OutOfStock: If there are too few; its data tells how many are left.
        """
        if self.stock < quantity:
            raise OutOfStock(f"Only {self.stock} left", data={"left": self.stock})
        self.stock -= quantity
        return self.stock

    @capability(
        description="Add delivered pieces to the stock. Returns the pieces in stock.",
        side_effects=True,
    )
    def add_stock(self, quantity: int) -> int:
        """Put delivered pieces on the shelves.

        Args:
            quantity: Number of pieces delivered.

        Returns:
            The pieces now in stock.
        """
        self.stock += quantity
        return self.stock
