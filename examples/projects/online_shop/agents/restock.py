"""A delivery from the supplier: a Job, run when the shelves are empty."""

from PyOrchestrate.agent import BaseThreadAgent
from PyOrchestrate.config import LoggerConfig


class RestockWarehouse(BaseThreadAgent):
    """Delivers pieces to the warehouse, then ends."""

    class Config(BaseThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")
        pieces: int = 100

    config: Config

    def execute(self) -> None:
        """Deliver the pieces.

        Raises:
            CapabilityError: If the warehouse cannot be called.
        """
        super().execute()
        stock = self.call_service(
            "warehouse",
            "add_stock",
            {"quantity": self.config.pieces},
            allow_side_effects=True,
        )
        self.logger.info(f"Delivery done: {stock} pieces in stock")
