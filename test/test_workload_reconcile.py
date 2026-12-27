from dataclasses import replace
from uuid import uuid4

import pytest

from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind
from PyOrchestrate.core.workloads.reconcile import reconcile, retry_delay, settle
from PyOrchestrate.core.workloads.spec import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    prepare_spec,
)
from PyOrchestrate.core.workloads.state import Instance, WorkloadState
from test.test_workload_specs import Worker


def deployment(target):
    return WorkloadState(
        prepare_spec(DeploymentSpec("app", AgentTemplate(Worker), target))
    )


def test_target_three_accounts_for_two_admitted_and_one_waiting_once():
    state = deployment(3)
    for index in range(3):
        instance = Instance(uuid4(), str(index), state.revision)
        if index < 2:
            instance.key = AttemptKey(instance.id, 1)
        state.instances[instance.id] = instance
    assert reconcile(state, 0).create == 0
    assert reconcile(state, 0).create == 0


def test_scale_down_revokes_pending_before_stopping_newest_attempt():
    state = deployment(1)
    first, second, queued = (
        Instance(uuid4(), str(i), state.revision) for i in range(3)
    )
    for instance in (first, second):
        instance.key = AttemptKey(instance.id, 1)
    state.instances = {item.id: item for item in (first, second, queued)}
    decision = reconcile(state, 0)
    assert decision.revoke == (queued.id,)
    assert decision.stop == (second.key,)


def test_deployment_clean_exit_delays_replacement():
    state = deployment(1)
    instance = Instance(uuid4(), "worker", state.revision, failure_streak=3)
    state.instances[instance.id] = instance
    settle(state, instance, OutcomeKind.SUCCEEDED, None, 10)
    assert instance.failure_streak == 0
    assert reconcile(state, 10.249).deadline == 10.25
    assert reconcile(state, 10.25).deadline is None


def test_failure_backoff_has_cap_and_clean_exit_resets_streak():
    assert [retry_delay(n) for n in range(1, 12)] == [
        1,
        2,
        4,
        8,
        16,
        32,
        64,
        128,
        256,
        300,
        300,
    ]


@pytest.mark.parametrize("kind", list(OutcomeKind))
@pytest.mark.parametrize("budget", [1, 2])
def test_job_outcomes_and_retry_budget(kind, budget):
    state = WorkloadState(prepare_spec(JobSpec("job", AgentTemplate(Worker), budget)))
    state.start_run()
    state.run.attempts_started = 1
    instance = Instance(uuid4(), "worker", state.revision)
    settle(state, instance, kind, None, 0)
    if kind in (OutcomeKind.FAILED, OutcomeKind.UNCONFIRMED) and budget == 2:
        assert state.run.result is None
        assert instance.eligible_at == 1
    else:
        expected = (
            OutcomeKind.SUCCEEDED
            if kind is OutcomeKind.SUCCEEDED
            else OutcomeKind.FAILED
        )
        assert state.run.result is expected


def test_scale_down_revokes_most_recent_pending_intent_after_retry():
    state = deployment(1)
    first = Instance(uuid4(), "retried", state.revision, intent_order=3)
    second = Instance(uuid4(), "already-queued", state.revision, intent_order=2)
    state.instances = {item.id: item for item in (first, second)}
    assert reconcile(state, 0).revoke == (first.id,)


def rolling(target, *instances, minimum=2):
    """A Deployment rolling onto revision 2; each instance is (revision, state)."""
    state = deployment(target)
    old = state.revision
    state.revision = current = replace(old, number=2)
    state.minimum_revision = minimum
    made = []
    for order, (number, status) in enumerate(instances, 1):
        item = Instance(uuid4(), str(order), old if number == 1 else current)
        item.admission_order = item.intent_order = order
        if status != "queued":
            item.key = AttemptKey(item.id, 1)
            item.active = status in ("ready", "stopping", "unready")
            item.ready = status in ("ready", "early", "stopping")
            item.stopping = status == "stopping"
            item.ready_since = 0.0 if status in ("ready", "stopping") else None
        state.instances[item.id] = item
        made.append(item)
    return state, made


def test_rollout_revokes_superseded_instances_without_an_attempt():
    state, (queued, retrying, current) = rolling(
        3, (1, "queued"), (1, "queued"), (2, "queued")
    )
    retrying.eligible_at = 50
    decision = reconcile(state, 0)
    assert set(decision.revoke) == {queued.id, retrying.id}
    assert decision.create == 2
    assert decision.deadline is None
    assert current.id not in decision.revoke


def test_rollout_stops_every_superseded_instance_that_is_not_ready():
    # "early" is ready before its launch is acknowledged: not serving yet.
    state, (first, second, _) = rolling(3, (1, "unready"), (1, "early"), (2, "unready"))
    decision = reconcile(state, 0)
    assert set(decision.stop) == {first.key, second.key}
    assert decision.create == 2


def test_rollout_stops_the_oldest_ready_instance_alone():
    state, (first, _, _) = rolling(3, (1, "ready"), (1, "ready"), (1, "ready"))
    decision = reconcile(state, 0)
    assert decision.stop == (first.key,)
    assert decision.create == 1


@pytest.mark.parametrize("blocker", ["queued", "early", "unready"])
def test_rollout_waits_for_the_replacement_to_be_ready(blocker):
    state, _ = rolling(3, (1, "ready"), (1, "ready"), (2, blocker))
    decision = reconcile(state, 0)
    assert (decision.stop, decision.revoke, decision.create) == ((), (), 0)


@pytest.mark.parametrize("revision", [1, 2])
def test_rollout_waits_for_a_stopping_instance(revision):
    state, _ = rolling(
        3, (1, "ready"), (1, "ready"), (2, "ready"), (revision, "stopping")
    )
    assert reconcile(state, 0).stop == ()


def test_rollout_waits_until_the_replacement_has_been_ready_for_long_enough():
    state, (first, _, new) = rolling(3, (1, "ready"), (1, "ready"), (2, "ready"))
    new.ready_since = 10.0
    early = reconcile(state, 12.0, min_ready_time=3.0)
    assert (early.stop, early.deadline) == ((), 13.0)
    later = reconcile(state, 13.0, min_ready_time=3.0)
    assert (later.stop, later.deadline) == ((first.key,), None)


def test_rollout_waits_for_missing_replicas_and_for_those_it_just_replaced():
    missing, _ = rolling(3, (1, "ready"), (1, "ready"))
    assert (reconcile(missing, 0).stop, reconcile(missing, 0).create) == ((), 1)
    state, (_, _, unready) = rolling(3, (1, "ready"), (1, "ready"), (1, "unready"))
    assert reconcile(state, 0).stop == (unready.key,)


def test_rollout_and_scale_down_never_stop_an_instance_twice():
    state, items = rolling(1, (1, "ready"), (1, "ready"), (1, "ready"))
    decision = reconcile(state, 0)
    assert decision.stop == (items[0].key, items[2].key)
    assert decision.create == 0


def test_shutdown_stops_everything_during_a_rollout():
    state, items = rolling(3, (1, "ready"), (1, "ready"), (2, "unready"))
    state.run.cancelled = True
    decision = reconcile(state, 0)
    assert set(decision.stop) == {item.key for item in items}
    assert decision.create == 0


def test_older_revisions_are_kept_until_a_rollout_is_requested():
    state, _ = rolling(
        4, (1, "ready"), (1, "unready"), (1, "queued"), (2, "ready"), minimum=1
    )
    decision = reconcile(state, 0)
    assert (decision.stop, decision.revoke, decision.create) == ((), (), 0)
