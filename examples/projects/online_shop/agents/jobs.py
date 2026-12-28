"""Work that starts, ends, and reports how it went."""

from PyOrchestrate.core.agent import BaseThreadAgent

from agents.log import INFO


class LoadWarehouse(BaseThreadAgent):
    """Fills the warehouse. Run it again with `pyorchestrate run-job`."""

    class Config(BaseThreadAgent.Config):
        logger_config = INFO
        pieces: int = 100

    config: Config

    def execute(self) -> None:
        """Deliver the pieces to the warehouse.

        Raises:
            CapabilityError: If the inventory Service cannot be called.
        """
        super().execute()
        total = self.call_service(
            "inventory",
            "add",
            {"quantity": self.config.pieces},
            allow_side_effects=True,
        )
        self.logger.info(f"Delivery done: {total} pieces in the warehouse")
