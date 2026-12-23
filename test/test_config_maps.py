import json
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event, Thread, current_thread
from types import MappingProxyType

import pytest

from PyOrchestrate import ConfigMapSpec, Orchestrator
from PyOrchestrate.core.workloads import controller
from PyOrchestrate.core.workloads.config_map import prepare_config_map
from test import test_workload_lifecycle

engine = test_workload_lifecycle.engine


def test_apply_config_map_owns_values_and_versions_content(engine):
    data = {"a": [1], "b": {"c": True}}
    first = engine.apply_config_map(ConfigMapSpec("settings", MappingProxyType(data)))
    published = engine._controller.config_maps
    data["a"].append(2)
    assert first.version == 1
    assert first.keys == ("a", "b")
    assert (
        engine.apply_config_map(ConfigMapSpec("settings", {"b": {"c": True}, "a": [1]}))
        == first
    )
    assert engine.apply_config_map(ConfigMapSpec("settings", data)).version == 2
    assert json.loads(published["settings"].prepared.canonical_json) == {
        "a": [1],
        "b": {"c": True},
    }
    with pytest.raises(TypeError):
        published["settings"] = None


def test_invalid_map_does_not_replace_published_version(engine):
    shared = [1]
    first = engine.apply_config_map(ConfigMapSpec("settings", {"x": [shared, shared]}))
    cycle = []
    cycle.append(cycle)
    for name, data, path in [
        ("", {}, "name"),
        (" settings", {}, "name"),
        ("settings", {"x ": 1}, "data"),
        ("settings", {"": 1}, "data"),
        ("settings", {"x": cycle}, r"data\.x\[0\]"),
        ("settings", {"x": {1: 2}}, r"data\.x"),
        ("settings", {"x": object()}, r"data\.x"),
        ("settings", {"x": [float("inf")]}, r"data\.x\[0\]"),
        ("settings", {"x": float("nan")}, r"data\.x"),
    ]:
        with pytest.raises(ValueError, match=path):
            engine.apply_config_map(ConfigMapSpec(name, data))
        assert engine.config_map("settings") == first


def test_map_lifecycle_follows_admissions():
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    spec = ConfigMapSpec("settings", {})
    try:
        with pytest.raises(KeyError):
            engine.config_map("missing")
        with pytest.raises(RuntimeError):
            engine.apply_config_map(spec)
        engine.start()
        first = engine.apply_config_map(spec)
    finally:
        engine.shutdown()
    with pytest.raises(RuntimeError):
        engine.apply_config_map(spec)
    assert engine.config_map("settings") == first


def test_concurrent_map_writers_return_their_own_version(engine, monkeypatch):
    first_published = Event()
    release_first = Event()
    first_result = Future()

    def publish(data):
        # Below the orchestrator, whose lock admits one change at a time.
        prepared = prepare_config_map(ConfigMapSpec("settings", data))
        return engine._controller.apply_config_map(prepared, tuple(data))

    class GatedFuture(Future):
        def result(self, timeout=None):
            value = super().result(timeout)
            if current_thread() is writer:
                first_published.set()
                assert release_first.wait(5)
            return value

    def write():
        try:
            first_result.set_result(publish({"first": 1}))
        except BaseException as error:
            first_result.set_exception(error)

    monkeypatch.setattr(controller, "Future", GatedFuture)
    writer = Thread(target=write)
    writer.start()
    try:
        assert first_published.wait(5)
        second = publish({"second": 2})
    finally:
        release_first.set()
        writer.join(5)
    assert not writer.is_alive()
    first = first_result.result(0)
    assert (first.version, first.keys) == (1, ("first",))
    assert (second.version, second.keys) == (2, ("second",))
    assert engine.config_map("settings") == second

    entered = Event()
    release = Event()

    def hold_inbox():
        entered.set()
        release.wait(5)

    control = engine._controller
    control._post(hold_inbox)
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            assert entered.wait(5)
            closing = executor.submit(control.close)
            test_workload_lifecycle.wait_for(lambda: control._inbox.qsize() == 1)
            queued = executor.submit(
                engine.apply_config_map, ConfigMapSpec("settings", {"third": 3})
            )
            test_workload_lifecycle.wait_for(lambda: control._inbox.qsize() == 2)
        finally:
            release.set()
        closing.result(timeout=5)
        with pytest.raises(RuntimeError, match="admissions are closed"):
            queued.result(timeout=5)
    assert engine.config_map("settings") == second


@pytest.mark.parametrize("data", [{"key": 1}, {"key": 2}])
def test_config_map_turn_services_due_retry_with_more_input_queued(engine, data):
    from PyOrchestrate import AgentTemplate, JobSpec

    control = engine._controller
    now = [100.0]
    control._clock = lambda: now[0]
    engine.apply_config_map(ConfigMapSpec("settings", {"key": 1}))
    engine.apply(JobSpec("retry", AgentTemplate(test_workload_lifecycle.Failing), 2))
    test_workload_lifecycle.wait_for(
        lambda: engine.workload("retry").next_retry_delay is not None
    )

    entered, first_release, tail_release = Event(), Event(), Event()

    def hold_first():
        entered.set()
        first_release.wait(5)

    # Raw inbox entries let the test hold the queue open without reconciling.
    control._inbox.put(hold_first)
    with ThreadPoolExecutor(max_workers=1) as executor:
        try:
            assert entered.wait(5)
            write = executor.submit(
                engine.apply_config_map, ConfigMapSpec("settings", data)
            )
            test_workload_lifecycle.wait_for(lambda: control._inbox.qsize() == 1)
            control._inbox.put(lambda: tail_release.wait(5))
            now[0] += 2
            first_release.set()
            write.result(timeout=5)
            assert engine.workload("retry").attempts_started == 2
        finally:
            first_release.set()
            tail_release.set()
