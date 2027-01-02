"""
An online shop that sells one product: customers buy it until the stock is over.

    python starter.py

The warehouse opens with 100 pieces. When they are gone every order is refused with
`out_of_stock`, until you run the `restock-warehouse` Job. Stop with Ctrl+C.
"""

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator, RunMode, ServiceSpec
from PyOrchestrate.config import LoggerConfig

from agents import Checkout, Customer, RestockWarehouse, Warehouse


def build_shop(address: str = "tcp://127.0.0.1:5555") -> Orchestrator:
    """Start an orchestrator and open the shop on it.

    Args:
        address: Where the CLI and the web console reach the orchestrator.

    Returns:
        The running orchestrator.
    """
    shop = Orchestrator(
        run_mode=RunMode.DAEMON,
        max_workers=8,
        command_zmq_address=address,
        # Without its name the web console can only look.
        allowed_commands={"console": "development"},
        logger_config=LoggerConfig(level="INFO"),
        name="online_shop",
    )
    shop.start()

    # The warehouse holds the stock: one replica only.
    shop.apply(DeploymentSpec("warehouse", Warehouse, 1))
    # Each one starts when the agent it calls is ready.
    shop.apply(DeploymentSpec("checkout", Checkout, 2, depends_on=["warehouse"]))
    shop.apply(DeploymentSpec("customer", Customer, 0, depends_on=["checkout"]))

    # The names the other agents call them by.
    for name in ("warehouse", "checkout"):
        shop.apply_service(ServiceSpec(name, workload=name))

    # Declared only: it runs when you ask, with `pyorchestrate run-job`.
    shop.apply(
        JobSpec(
            "restock-warehouse",
            RestockWarehouse,
            start="manual",
            depends_on=["warehouse"],
        )
    )
    return shop


if __name__ == "__main__":
    build_shop().join()
