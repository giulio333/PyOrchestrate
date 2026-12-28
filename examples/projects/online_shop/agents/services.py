"""The departments of the shop. Each one only answers when it is called.

`Orders` is the one that calls the others. It does not catch the errors they raise,
so whoever placed the order gets them as they are.
"""

import random
import time
from typing import Any

from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.capabilities import capability

from agents.errors import CardRefused, NoCourier, OutOfStock
from agents.log import INFO


class Inventory(BaseThreadAgent):
    """Holds the pieces in the warehouse, so it must run as a single replica."""

    class Config(BaseThreadAgent.Config):
        logger_config = INFO

    config: Config

    def setup(self) -> None:
        """Start with an empty warehouse."""
        super().setup()
        self.pieces = 0

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        super().execute()
        self.control_events.stop_event.wait()

    @capability(
        description=(
            "Add pieces to the warehouse stock, as a delivery or an order given "
            "up does. Returns the pieces now in stock."
        ),
        side_effects=True,
    )
    def add(self, quantity: int) -> int:
        """Put pieces in the warehouse.

        Args:
            quantity: Number of pieces to add.

        Returns:
            The pieces now in the warehouse.
        """
        self.pieces += quantity
        return self.pieces

    @capability(
        description=(
            "Remove pieces from the stock for an order. Returns the pieces left. "
            "Takes nothing when there are fewer than asked."
        ),
        side_effects=True,
        errors=[OutOfStock],
    )
    def take(self, quantity: int) -> int:
        """Take pieces for an order, if there are enough.

        Args:
            quantity: Number of pieces wanted.

        Returns:
            The pieces left in the warehouse.

        Raises:
            OutOfStock: If there are too few; its data tells how many are left.
        """
        if self.pieces < quantity:
            raise OutOfStock(f"Only {self.pieces} left", data={"left": self.pieces})
        self.pieces -= quantity
        return self.pieces

    @capability(
        description=("Number of pieces now in stock. Changes nothing."),
    )
    def count(self) -> int:
        """Tell how many pieces are left.

        Returns:
            The pieces in the warehouse.
        """
        return self.pieces


class Payments(BaseProcessAgent):
    """A bank that is slow and refuses some cards."""

    class Config(BaseProcessAgent.Config):
        logger_config = INFO
        refusal_rate: float = 0.1

    config: Config

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        super().execute()
        self.control_events.stop_event.wait()

    @capability(
        description=(
            "Charge the customer's card with an amount in euros. Takes a fraction "
            "of a second."
        ),
        side_effects=True,
        errors=[CardRefused],
    )
    def pay(self, amount: float) -> None:
        """Charge a card, slowly and not always with success.

        Args:
            amount: Sum to charge, in euros.

        Raises:
            CardRefused: If the bank refuses the card.
        """
        time.sleep(random.uniform(0.1, 0.3))
        if random.random() < self.config.refusal_rate:
            raise CardRefused("Card refused")


class Shipping(BaseThreadAgent):
    """A courier that sometimes has nobody to send."""

    class Config(BaseThreadAgent.Config):
        logger_config = INFO
        no_courier_rate: float = 0.05

    config: Config

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        super().execute()
        self.control_events.stop_event.wait()

    @capability(
        description=(
            "Hand a paid order to a courier and return the parcel identifier. "
            "Takes a fraction of a second. It does not check the payment."
        ),
        side_effects=True,
        errors=[NoCourier],
    )
    def send(self, order_id: str) -> str:
        """Send the parcel of an order.

        Args:
            order_id: Identifier of the paid order.

        Returns:
            The identifier of the parcel.

        Raises:
            NoCourier: If no courier is available.
        """
        time.sleep(random.uniform(0.2, 0.5))
        if random.random() < self.config.no_courier_rate:
            raise NoCourier("No courier available")
        return f"parcel-{order_id}"


class Orders(BaseThreadAgent):
    """Takes an order through the warehouse, the bank and the courier."""

    class Config(BaseThreadAgent.Config):
        logger_config = INFO
        price: float = 9.9

    config: Config

    def execute(self) -> None:
        """Stay up to serve calls until the agent is asked to stop."""
        super().execute()
        self.control_events.stop_event.wait()

    @capability(
        description=(
            "Buy pieces: take them from the warehouse, charge the card and ship "
            "them. Returns the parcel identifier. When the order fails the pieces "
            "go back in stock."
        ),
        side_effects=True,
        errors=[OutOfStock, CardRefused, NoCourier],
    )
    def buy(self, order_id: str, quantity: int) -> str:
        """Take the pieces, charge the card and send the parcel.

        Args:
            order_id: Identifier of the order.
            quantity: Number of pieces bought.

        Returns:
            The identifier of the parcel.

        Raises:
            ServiceError: The one of the department that refused the order.
            CapabilityError: If a department cannot be called or fails.
        """
        self.call("inventory", "take", quantity=quantity)
        try:
            amount = quantity * self.config.price
            self.call("payments", "pay", amount=amount)
            return self.call("shipping", "send", order_id=order_id)
        except Exception:
            # Nobody is going to receive the pieces: put them back.
            self.call("inventory", "add", quantity=quantity)
            raise

    def call(self, service: str, capability: str, **args: Any) -> Any:
        """Call a department of the shop.

        Args:
            service: Name of the Service.
            capability: Name of the capability.
            **args: Arguments of the capability.

        Returns:
            What the capability returns.

        Raises:
            CapabilityError: If the call fails or times out.
        """
        return self.call_service(service, capability, args, allow_side_effects=True)
