from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import MappingProxyType
from typing import ClassVar, Literal

import pytest

from PyOrchestrate import AgentTemplate, ConfigMapRef, ConfigMapSpec, DeploymentSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.utilities.validation import check
from PyOrchestrate.core.workloads.config_map import prepare_config_map
from PyOrchestrate.core.workloads.spec import prepare_spec
from test import test_workload_lifecycle

engine = test_workload_lifecycle.engine


class Worker(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        limit: int = 2
        delay: float = 0.5
        fixed: Literal[1] = 1
        queues: list[dict[str, list[int | None]]] = []
        unsupported: tuple[int, ...] = ()
        shared: ClassVar[int] = 0
        read_only: int = property(lambda self: 1)
        _private: int = 1

        @check("limit", "must be nonnegative")
        def check_limit(self) -> bool:
            if self.limit == 42:
                self.limit = True
            return self.limit >= 0

    def execute(self):
        super().execute()


def deployment(refs=None, *, target=0, agent=Worker, config=None):
    return DeploymentSpec("app", AgentTemplate(agent, config, config_refs=refs), target)


def test_reference_overrides_only_its_typed_field(engine):
    values = {"batch": 4, "queues": [{"one": [1, None]}]}
    engine.apply_config_map(ConfigMapSpec("defaults", values))
    refs = {
        "limit": ConfigMapRef("defaults", "batch"),
        "queues": ConfigMapRef("defaults", "queues"),
    }
    inline = Worker.Config(limit=2, delay=0.5)
    template = deployment(MappingProxyType(refs), config=inline)
    prepared = prepare_spec(template, config_maps=published(engine))
    assert prepared.config_maps == (
        prepare_config_map(ConfigMapSpec("defaults", values)),
    )
    assert prepared.spec.template.config_refs is None
    assert (inline.limit, inline.delay, inline.queues) == (2, 0.5, [])
    assert template.template.config_refs == refs
    first, _ = prepared.revision(1).copy_inputs()
    assert (first.limit, first.delay) == (4, 0.5)
    first.limit = 9
    first.queues[0]["one"].append(3)
    assert first.limit == 9
    second, _ = prepared.revision(1).copy_inputs()
    assert (second.limit, second.queues) == (4, values["queues"])


@pytest.mark.parametrize(
    ("field", "ref", "error"),
    [
        ("limit", ConfigMapRef("absent", "key"), "config.limit.*absent"),
        ("limit", ConfigMapRef("defaults", "absent"), "config.limit.*absent"),
        ("extra", ConfigMapRef("defaults", "good"), "config.extra.*defaults"),
        ("limit", ConfigMapRef("defaults", "bad_bool"), "config.limit.*bad_bool"),
        ("fixed", ConfigMapRef("defaults", "bad_bool"), "config.fixed.*bad_bool"),
        ("delay", ConfigMapRef("defaults", "bad_text"), "config.delay.*bad_text"),
        ("queues", ConfigMapRef("defaults", "bad_list"), "config.queues.*bad_list"),
        ("limit", "defaults.good", "config.limit.*ConfigMapRef"),
        ("limit", ConfigMapRef("defaults", " key"), "config.limit.*key"),
        ("limit", ConfigMapRef("defaults", "negative"), r"(?s)defaults.*nonnegative"),
        ("limit", ConfigMapRef("defaults", "normalize"), "config.limit.*normalize"),
        ("unsupported", ConfigMapRef("defaults", "bad_list"), "unsupported annotation"),
        ("shared", ConfigMapRef("defaults", "good"), "unsupported annotation"),
        ("read_only", ConfigMapRef("defaults", "good"), "instance field"),
        ("_private", ConfigMapRef("defaults", "good"), "public field"),
    ],
)
def test_invalid_resolved_config_keeps_previous_workload(engine, field, ref, error):
    engine.apply_config_map(
        ConfigMapSpec(
            "defaults",
            {
                "good": 1,
                "bad_bool": True,
                "bad_text": "1",
                "negative": -1,
                "bad_list": [{"one": ["2"]}],
                "normalize": 42,
            },
        )
    )
    original = engine.apply(deployment())
    with pytest.raises(ValueError, match=error):
        engine.apply(deployment({field: ref}, target=1))
    assert engine.workload("app") == original
    assert engine.worker_pool.occupied_count == 0


def published(engine):
    return {
        name: item.prepared for name, item in engine.resources().config_maps.items()
    }


def test_apply_rejects_a_map_recreated_with_other_values(engine):
    """The new map restarts from version 1, which the old one had too."""
    engine.apply_config_map(ConfigMapSpec("defaults", {"batch": 1}))
    spec = deployment({"limit": ConfigMapRef("defaults", "batch")})
    stale = prepare_spec(spec, config_maps=published(engine))
    engine.remove_config_map("defaults")
    engine.apply_config_map(ConfigMapSpec("defaults", {"batch": 2}))

    with pytest.raises(ValueError, match="defaults.*reapply"):
        engine._accept(stale)
    assert engine.workloads() == ()


@pytest.mark.parametrize("changed", ["defaults", "other"])
def test_apply_rejects_referenced_map_changed_during_validation(engine, changed):
    entered = Event()
    release = Event()
    seen = []

    class Validated(Worker):
        class Config(Worker.Config):
            @check("limit", "could not check bound values")
            def check_bound_values(self) -> bool:
                seen.append((self.limit, self.delay))
                entered.set()
                assert release.wait(5)
                return True

    engine.apply_config_map(ConfigMapSpec("defaults", {"batch": 1, "delay": 1.0}))
    spec = deployment(
        {
            "limit": ConfigMapRef("defaults", "batch"),
            "delay": ConfigMapRef("defaults", "delay"),
        },
        agent=Validated,
    )

    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(engine.apply, spec)
        try:
            assert entered.wait(5)
            engine.apply_config_map(ConfigMapSpec(changed, {"batch": 2, "delay": 2.0}))
        finally:
            release.set()
        if changed == "defaults":
            with pytest.raises(ValueError, match="defaults.*reapply"):
                pending.result(timeout=5)
            assert engine.workloads() == ()
            assert engine.apply(spec).attempts_started == 0
            assert seen == [(1, 1.0), (2, 2.0)]
        else:
            assert pending.result(timeout=5).attempts_started == 0
            assert seen == [(1, 1.0)]
