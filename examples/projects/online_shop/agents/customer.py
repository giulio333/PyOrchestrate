"""The customers: each replica places one order after the other."""

import random
from uuid import uuid4

from PyOrchestrate.core.agent import PeriodicThreadAgent
from PyOrchestrate.core.capabilities import CapabilityError, ServiceError

from agents.log import INFO


class Customer(PeriodicThreadAgent):
    """Buys one to three pieces every two seconds."""

    class Config(PeriodicThreadAgent.Config):
        logger_config = INFO
        execution_interval: float = 2.0
        limit: int = -1

    config: Config

    def runner(self) -> None:
        """Place an order and log how it went."""
        super().runner()
        order_id = uuid4().hex[:8]
        quantity = random.randint(1, 3)
        try:
            parcel = self.call_service(
                "orders",
                "buy",
                {"order_id": order_id, "quantity": quantity},
                timeout=10.0,
                allow_side_effects=True,
            )
        except ServiceError as error:
            # Expected, so it is before CapabilityError, that has the others too.
            self.logger.warning(f"Order {order_id} refused, {error.reason}: {error}")
            return
        except CapabilityError as error:
            if not self.control_events.stop_event.is_set():
                self.logger.error(f"Order {order_id} failed: {error}")
            return
        self.logger.info(f"Order {order_id} shipped as {parcel}")
