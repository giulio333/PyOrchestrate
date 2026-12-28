"""
An online shop: customers buy, the departments serve them, some are refused.

    python starter.py

The warehouse is filled once with 100 pieces. When they are gone every order is
refused with `out_of_stock`, until you run the `load-warehouse` Job again. Stop with
Ctrl+C.
"""

from PyOrchestrate import (
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
    ServiceSpec,
)
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.core.utilities.messaging import DEFAULT_ZMQ_ADDRESS

from agents import (
    Customer,
    Inventory,
    LoadWarehouse,
    Orders,
    Payments,
    Shipping,
)


def build_shop(address: str = DEFAULT_ZMQ_ADDRESS) -> Orchestrator:
    """Start an orchestrator and open the shop on it.

    Args:
        address: Where the CLI and the web console reach the orchestrator.

    Returns:
        The running orchestrator.
    """
    shop = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            max_workers=16,
            command_zmq_address=address,
            logger_config=LoggerConfig(level="INFO"),
        ),
        name="online_shop",
    )
    shop.start()

    # The departments. Inventory holds the stock: one replica only.
    shop.apply(DeploymentSpec("inventory", Inventory, 1))
    shop.apply(DeploymentSpec("payments", Payments, 2))
    shop.apply(DeploymentSpec("shipping", Shipping, 2))
    shop.apply(DeploymentSpec("orders", Orders, 3))

    # The names the other agents call them by.
    for name in ("inventory", "payments", "shipping", "orders"):
        shop.apply_service(ServiceSpec(name, workload=name))

    # The first delivery, then the customers. A call to a department that is not
    # ready yet fails: the Job tries again, the customers at their next round.
    shop.apply(JobSpec("load-warehouse", LoadWarehouse, max_attempts=5))
    shop.apply(DeploymentSpec("customer", Customer, 3))
    return shop


if __name__ == "__main__":
    build_shop().join()
