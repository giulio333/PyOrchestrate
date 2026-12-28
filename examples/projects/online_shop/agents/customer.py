"""The customers: each replica places one order after the other."""

import random

from PyOrchestrate.agent import CapabilityError, PeriodicThreadAgent, ServiceError
from PyOrchestrate.config import LoggerConfig


class Customer(PeriodicThreadAgent):
    """Buys one to three pieces every two seconds."""

    class Config(PeriodicThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")
        execution_interval: float = 2.0
        limit: int = -1

    config: Config

    def runner(self) -> None:
        """Place an order and log how it went."""
        super().runner()
        quantity = random.randint(1, 3)

        try:
            amount = self.call_service(
                "checkout",
                "place_order",
                {"quantity": quantity},
                allow_side_effects=True,
            )

        except ServiceError as error:
            # Expected, so it is before CapabilityError, that has the others too.
            self.logger.warning(f"Order of {quantity} refused, {error.reason}: {error}")
            return

        except CapabilityError as error:
            if not self.control_events.stop_event.is_set():
                self.logger.error(f"Order of {quantity} failed: {error}")
            return

        self.logger.info(f"Bought {quantity} for {amount} euros")
