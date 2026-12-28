"""What can go wrong with an order, and is not a bug."""

from PyOrchestrate.core.capabilities import ServiceError


class OutOfStock(ServiceError):
    """There are fewer pieces in the warehouse than asked."""

    reason = "out_of_stock"


class CardRefused(ServiceError):
    """The bank refuses the card."""

    reason = "card_refused"


class NoCourier(ServiceError):
    """No courier is available now."""

    reason = "no_courier"
