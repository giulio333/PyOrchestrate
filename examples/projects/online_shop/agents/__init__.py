"""The agents of the online shop."""

from agents.customer import Customer
from agents.jobs import LoadWarehouse
from agents.services import Inventory, Orders, Payments, Shipping

__all__ = [
    "Customer",
    "Inventory",
    "LoadWarehouse",
    "Orders",
    "Payments",
    "Shipping",
]
