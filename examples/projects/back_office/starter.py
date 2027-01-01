"""
The back office of a busy online shop: 15 Deployments and 8 Jobs, some in trouble.

    python starter.py

A scene to look at in the web console, with a bit of everything: calls between agents, a
workload that keeps failing, Jobs that end well, fail or try again. After a minute more
orders arrive and a new release goes out. Stop with Ctrl+C.
"""

from threading import Timer

from PyOrchestrate import (
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    GatewayConfig,
    JobSpec,
    Orchestrator,
    RouteSpec,
    RunMode,
    ServiceSpec,
)
from PyOrchestrate.config import LoggerConfig

from agents import (
    AuditWriter,
    BatchJob,
    FraudScorer,
    GeoLookup,
    Notifier,
    OrderIntake,
    PaymentWebhook,
    QueueWorker,
    StockKeeper,
)

# One less than what starts at once: the last replica waits until a Job ends.
WORKER_SLOTS = 52

# Service -> the workload that answers. The other agents call it by the first name.
SERVICES = {
    "stock": "inventory",
    "fraud": "fraud-scorer",
    "notifications": "customer-notifications",
    "orders": "orders-ingest",
    "search": "search-indexer",
}


def queue_worker(name: str, replicas: int, queue: str) -> DeploymentSpec:
    """A Deployment that only goes through its queue."""
    return DeploymentSpec(
        name, QueueWorker, replicas, config=QueueWorker.Config(queue=queue)
    )


def email_dispatcher(queue: str) -> DeploymentSpec:
    """The Deployment that takes the size of its batches from a ConfigMap."""
    return DeploymentSpec(
        "email-dispatcher",
        QueueWorker,
        2,
        config=QueueWorker.Config(queue=queue),
        config_refs={"batch_size": ConfigMapRef("limits", "batch_size")},
    )


def apply_deployments(office: Orchestrator) -> None:
    """Declare what is always running."""
    office.apply(DeploymentSpec("inventory", StockKeeper, 3))
    office.apply(DeploymentSpec("fraud-scorer", FraudScorer, 2))
    office.apply(DeploymentSpec("customer-notifications", Notifier, 2))
    # These two call the ones above, so they wait for them.
    office.apply(
        DeploymentSpec(
            "orders-ingest", OrderIntake, 4, depends_on=["inventory", "fraud-scorer"]
        )
    )
    office.apply(
        DeploymentSpec(
            "payments-webhook",
            PaymentWebhook,
            2,
            depends_on=["customer-notifications"],
        )
    )
    office.apply(queue_worker("search-indexer", 3, "search"))
    office.apply(DeploymentSpec("audit-writer", AuditWriter, 2))
    office.apply(email_dispatcher("email"))
    # It fails every 10 to 30 seconds, and is started again each time.
    office.apply(DeploymentSpec("geo-lookup", GeoLookup, 2))
    office.apply(queue_worker("image-resizer", 12, "images"))
    office.apply(queue_worker("price-updater", 1, "prices"))
    office.apply(queue_worker("session-cleaner", 1, "sessions"))
    office.apply(queue_worker("metrics-rollup", 1, "metrics"))
    office.apply(queue_worker("report-api", 2, "reports"))


def apply_jobs(office: Orchestrator) -> None:
    """Declare the work that ends, well or badly."""
    job = BatchJob.Config
    office.apply(JobSpec("backfill-2025", BatchJob, config=job(seconds=1500)))
    office.apply(JobSpec("rebuild-search-index", BatchJob, config=job(seconds=300)))
    office.apply(JobSpec("rotate-keys", BatchJob, config=job(seconds=10)))
    # The first attempt fails, the second one does it.
    office.apply(
        JobSpec(
            "import-catalogue",
            BatchJob,
            max_attempts=3,
            config=job(failing_attempts=1, error="The supplier did not answer"),
        )
    )
    office.apply(
        JobSpec(
            "cleanup-temp-files",
            BatchJob,
            config=job(seconds=5, failing_attempts=1, error="Disk full"),
        )
    )
    office.apply(JobSpec("nightly-report", BatchJob, config=job(seconds=15)))
    # It starts when the report is done, and none of its attempts succeeds.
    office.apply(
        JobSpec(
            "send-invoices",
            BatchJob,
            max_attempts=3,
            depends_on=["nightly-report"],
            config=job(seconds=5, failing_attempts=3, error="The mail server hung up"),
        )
    )
    # Declared only: it runs when you ask, with `pyorchestrate run-job`.
    office.apply(JobSpec("sync-suppliers", BatchJob, start="manual"))


def build_back_office(
    address: str = "tcp://127.0.0.1:5555", gateway_port: int = 8001
) -> Orchestrator:
    """Start an orchestrator and open the back office on it.

    Args:
        address: Where the CLI and the web console reach the orchestrator.
        gateway_port: The local port of the HTTP gateway.

    Returns:
        The running orchestrator.
    """
    office = Orchestrator(
        run_mode=RunMode.DAEMON,
        max_workers=WORKER_SLOTS,
        command_zmq_address=address,
        # Without its name the web console can only look.
        allowed_commands={"console": "development"},
        logger_config=LoggerConfig(level="INFO"),
        name="back_office",
        gateway=GatewayConfig(
            port=gateway_port,
            routes=[
                RouteSpec("orders", path="/orders", capabilities=["pending"]),
                RouteSpec("search", path="/search", capabilities=["pending"]),
                RouteSpec("fraud", path="/fraud", capabilities=["score"]),
            ],
        ),
    )
    office.start()

    office.apply_config_map(ConfigMapSpec("limits", {"batch_size": 100}))
    # Nobody takes a value from this one.
    office.apply_config_map(ConfigMapSpec("site", {"region": "eu", "currency": "EUR"}))
    for service, workload in SERVICES.items():
        office.apply_service(ServiceSpec(service, workload=workload))

    apply_deployments(office)
    apply_jobs(office)
    # The last one: a replica of it has no worker slot until a Job ends.
    office.apply(queue_worker("thumbnail-warmer", 8, "thumbnails"))
    return office


def make_changes(office: Orchestrator) -> None:
    """More orders arrive, and a new release of a workload goes out."""
    office.scale("orders-ingest", 6)
    # The replicas keep the revision they started with until the rollout.
    office.apply(email_dispatcher("email-v2"))
    office.rollout("email-dispatcher")


def main() -> None:
    """Open the back office, and change something in it after a minute."""
    office = build_back_office()
    changes = Timer(60, make_changes, [office])
    changes.daemon = True  # Ctrl+C does not wait for it.
    changes.start()
    office.join()


if __name__ == "__main__":
    main()
