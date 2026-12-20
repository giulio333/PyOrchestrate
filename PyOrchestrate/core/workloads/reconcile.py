"""Pure scheduling decisions for an individual workload."""

from dataclasses import dataclass
from uuid import UUID

from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind
from PyOrchestrate.core.workloads.spec import JobSpec
from PyOrchestrate.core.workloads.state import Instance, WorkloadState


@dataclass(frozen=True)
class ReconcileDecision:
    create: int
    revoke: tuple[UUID, ...]
    stop: tuple[AttemptKey, ...]
    deadline: float | None


def retry_delay(failure_streak: int) -> float:
    return float(min(30, 2 ** min(5, max(0, failure_streak - 1))))


def reconcile(workload: WorkloadState, now: float) -> ReconcileDecision:
    pending = []
    admitted = []
    for instance in workload.instances.values():
        if instance.key is None:
            pending.append(instance)
        elif not instance.stopping:
            admitted.append(instance)
    count = len(pending) + len(admitted)
    excess = max(0, count - workload.target)
    pending.sort(key=lambda item: item.intent_order)
    revoked = pending[::-1][:excess]
    newest_admitted = sorted(admitted, key=lambda item: item.admission_order)
    stopped = newest_admitted[::-1][: max(0, excess - len(revoked))]
    deadline = min(
        (
            item.eligible_at
            for item in pending[: len(pending) - len(revoked)]
            if item.eligible_at > now
        ),
        default=None,
    )
    return ReconcileDecision(
        max(0, workload.target - count),
        tuple(item.id for item in revoked),
        tuple(item.key for item in stopped if item.key is not None),
        deadline,
    )


def settle(
    workload: WorkloadState,
    instance: Instance,
    outcome: OutcomeKind,
    reason: str | None,
    now: float,
) -> None:
    workload.reason = reason
    spec = workload.prepared.spec
    if isinstance(spec, JobSpec):
        if workload.cancelled:
            workload.result = OutcomeKind.CANCELLED
        elif outcome is OutcomeKind.SUCCEEDED:
            workload.result = outcome
        elif (
            outcome is OutcomeKind.CANCELLED
            or workload.attempts_started >= spec.max_attempts
        ):
            workload.result = OutcomeKind.FAILED
    instance.key = None
    instance.active = instance.ready = instance.startup_expired = False
    if outcome is OutcomeKind.SUCCEEDED:
        instance.failure_streak = 0
        instance.eligible_at = now + 0.25
    else:
        instance.failure_streak += 1
        instance.eligible_at = now + retry_delay(instance.failure_streak)
