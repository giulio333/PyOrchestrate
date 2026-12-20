"""Exact-key reservation tests."""

from uuid import uuid4

from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.orchestrator.worker_pool import WorkerPoolScheduler


def test_capacity_and_duplicate_reservations():
    pool = WorkerPoolScheduler(1)
    first, second = AttemptKey(uuid4(), 1), AttemptKey(uuid4(), 1)
    assert pool.try_reserve(first)
    assert not pool.try_reserve(first)
    assert not pool.try_reserve(second)
    assert pool.occupied_count == 1
    assert pool.release(first)
    assert pool.occupied_count == 0
    assert pool.try_reserve(second)


def test_late_release_does_not_touch_a_replacement():
    pool = WorkerPoolScheduler(1)
    instance = uuid4()
    first, replacement = AttemptKey(instance, 1), AttemptKey(instance, 2)
    assert pool.try_reserve(first)
    assert pool.release(first)
    assert pool.try_reserve(replacement)
    assert not pool.release(first)
    assert pool.occupied_count == 1
