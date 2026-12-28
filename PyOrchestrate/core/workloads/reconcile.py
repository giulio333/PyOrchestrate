"""Pure scheduling decisions for an individual workload."""

from dataclasses import dataclass
from uuid import UUID

from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind
from PyOrchestrate.core.workloads.state import Instance, WorkloadState


@dataclass(frozen=True)
class ReconcileDecision:
    create: int
    revoke: tuple[UUID, ...]
    stop: tuple[AttemptKey, ...]
    deadline: float | None


def retry_delay(failure_streak: int) -> float:
    return float(min(300, 2 ** min(9, max(0, failure_streak - 1))))


def _superseded(
    workload: WorkloadState,
    running: list[Instance],
    now: float,
    min_ready_time: float,
) -> tuple[list[Instance], list[Instance]]:
    """Split running instances into those a rollout stops now and those it keeps."""
    minimum = workload.minimum_revision
    old = [item for item in running if item.revision.number < minimum]
    unready = [item for item in old if not (item.ready and item.active)]
    if unready:
        return unready, [item for item in running if item not in unready]
    complete = len(workload.instances) >= workload.target and all(
        # Replacements must have proved themselves; the old ones only serve.
        (since := item.available_at(0 if item in old else min_ready_time)) is not None
        and since <= now
        for item in workload.instances.values()
    )
    if not old or not complete:
        return [], running
    oldest = min(old, key=lambda item: item.admission_order)
    return [oldest], [item for item in running if item is not oldest]


def reconcile(
    workload: WorkloadState, now: float, min_ready_time: float = 0.0
) -> ReconcileDecision:
    """Decide the next step toward the target and, in a rollout, the revision.

    A rollout stops one ready instance at a time and waits until every other
    one has been ready for ``min_ready_time``. Superseded instances that are not
    serving are replaced at once.
    """
    pending = []
    replaced = []
    running = []
    for instance in workload.instances.values():
        if instance.key is not None:
            if not instance.stopping:
                running.append(instance)
        elif instance.revision.number < workload.minimum_revision:
            replaced.append(instance)
        else:
            pending.append(instance)
    superseded, admitted = _superseded(workload, running, now, min_ready_time)
    count = len(pending) + len(admitted)
    excess = max(0, count - workload.target)
    pending.sort(key=lambda item: item.intent_order)
    revoked = pending[::-1][:excess]
    newest_admitted = sorted(admitted, key=lambda item: item.admission_order)
    stopped = newest_admitted[::-1][: max(0, excess - len(revoked))]
    wakes = [item.eligible_at for item in pending[: len(pending) - len(revoked)]]
    wakes += [
        available_at
        for item in admitted
        if (available_at := item.available_at(min_ready_time)) is not None
    ]
    deadline = min((wake for wake in wakes if wake > now), default=None)
    return ReconcileDecision(
        max(0, workload.target - count),
        tuple(item.id for item in (*replaced, *revoked)),
        tuple(item.key for item in (*superseded, *stopped) if item.key is not None),
        deadline,
    )


def settle(
    workload: WorkloadState,
    instance: Instance,
    outcome: OutcomeKind,
    reason: str | None,
    now: float,
    retry: bool = True,
) -> None:
    run = workload.run
    assert run is not None  # Without one there are no instances.
    run.reason = reason
    if run.max_attempts is not None:  # A Job.
        if run.cancelled:
            run.result = OutcomeKind.CANCELLED
        elif outcome is OutcomeKind.SUCCEEDED:
            run.result = outcome
            workload.succeeded = True
        elif (
            outcome is OutcomeKind.CANCELLED
            or not retry
            or run.attempts_started >= run.max_attempts
        ):
            run.result = OutcomeKind.FAILED
    instance.key = None
    instance.active = instance.ready = instance.startup_expired = False
    instance.end_ready(now)
    if outcome is OutcomeKind.SUCCEEDED:
        instance.failure_streak = 0
        instance.eligible_at = now + 0.25
    else:
        instance.failure_streak += 1
        instance.eligible_at = now + retry_delay(instance.failure_streak)
