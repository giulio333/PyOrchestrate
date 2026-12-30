from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import pickle
from uuid import uuid4

import pytest

from PyOrchestrate.core.agent.base_agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.workloads.config_map import (
    ConfigMapRef,
    ConfigMapSpec,
    prepare_config_map,
)
from PyOrchestrate.core.workloads.spec import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    prepare_spec,
)
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for


class Worker(BaseThreadAgent):
    def execute(self):
        super().execute()

    class Config(BaseThreadAgent.Config):
        values: list[list[int]] = [[1]]
        nested: BaseThreadAgent.Config | None = None


class ProcessWorker(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        value: object = None

    def execute(self):
        super().execute()


class Writer(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        path: str = ""

    config: Config

    def execute(self):
        super().execute()
        Path(self.config.path).touch()


@pytest.mark.parametrize(
    "spec",
    [
        JobSpec("", AgentTemplate(Worker)),
        JobSpec(" padded ", AgentTemplate(Worker)),
        JobSpec("job", AgentTemplate(object)),
        JobSpec("job", AgentTemplate(Worker), 0),
        DeploymentSpec("app", AgentTemplate(Worker), False),
        DeploymentSpec("app", AgentTemplate(Worker), -1),
        JobSpec("job", AgentTemplate(Worker, object())),
        JobSpec("job", AgentTemplate(Worker, plugin=object())),
    ],
)
def test_validate_workload_specs(spec):
    with pytest.raises(ValueError):
        prepare_spec(spec)


def test_validate_zero_replicas():
    assert (
        prepare_spec(DeploymentSpec("app", AgentTemplate(Worker), 0)).spec.replicas == 0
    )


def test_prepare_spec_owns_nested_config():
    config = Worker.Config(values=[[1]])
    prepared = prepare_spec(JobSpec("job", AgentTemplate(Worker, config)))
    config.values[0].append(2)
    first, _ = prepared.revision(1).copy_inputs()
    first.values[0].append(3)
    second, _ = prepared.revision(1).copy_inputs()
    assert second.values == [[1]]


def test_process_template_rejects_non_spawnable_inputs():
    class Local(ProcessWorker):
        pass

    with pytest.raises(ValueError, match="agent_class"):
        prepare_spec(JobSpec("job", AgentTemplate(Local)))
    with pytest.raises(ValueError, match="config"):
        prepare_spec(
            JobSpec(
                "job",
                AgentTemplate(ProcessWorker, ProcessWorker.Config(value=lambda: 1)),
            )
        )


def test_nested_config_class_defaults_are_owned():
    class Nested(Worker.Config):
        items: list[int] = []

    config = Worker.Config(nested=Nested())
    prepared = prepare_spec(JobSpec("job", AgentTemplate(Worker, config)))
    config.nested.items.append(1)
    first, _ = prepared.revision(1).copy_inputs()
    assert first.nested.items == []
    first.nested.items.append(2)
    second, _ = prepared.revision(1).copy_inputs()
    assert second.nested.items == []


@pytest.mark.parametrize("agent", [Worker, ProcessWorker])
def test_a_spec_takes_the_agent_class_in_place_of_a_template(agent):
    job, deployment = JobSpec("job", agent), DeploymentSpec("app", agent, 2)

    assert job.template == deployment.template == AgentTemplate(agent)
    assert job == JobSpec("job", AgentTemplate(agent))
    assert deployment == DeploymentSpec("app", AgentTemplate(agent), 2)


def test_a_spec_takes_the_inputs_of_the_agent_beside_its_class():
    config, plugin = Worker.Config(values=[[2]]), Worker.Plugin()
    refs = {"values": ConfigMapRef("defaults", "values")}
    template = AgentTemplate(Worker, config, plugin, refs)
    given = {"config": config, "plugin": plugin, "config_refs": refs}

    assert JobSpec("job", Worker, **given) == JobSpec("job", template)
    assert DeploymentSpec("app", Worker, 2, **given) == DeploymentSpec(
        "app", template, 2
    )


@pytest.mark.parametrize("spec", [JobSpec, DeploymentSpec])
@pytest.mark.parametrize(
    "given",
    [{"config": Worker.Config()}, {"plugin": Worker.Plugin()}, {"config_refs": {}}],
)
def test_a_template_has_its_own_inputs(spec, given):
    with pytest.raises(ValueError, match="AgentTemplate has its own"):
        spec("name", AgentTemplate(Worker), **given)


def test_a_config_in_the_place_of_a_number_is_told_apart():
    with pytest.raises(ValueError, match="max_attempts .*: pass a Config as config="):
        prepare_spec(JobSpec("job", Worker, Worker.Config()))
    with pytest.raises(ValueError, match="replicas .*: pass a Config as config="):
        prepare_spec(DeploymentSpec("app", Worker, Worker.Config()))


def test_a_deployment_keeps_one_replica_by_default():
    assert DeploymentSpec("app", Worker) == DeploymentSpec("app", Worker, 1)


def test_the_agents_run_with_the_config_beside_their_class(tmp_path):
    def config(name):
        return Writer.Config(path=str(tmp_path / name))

    with running_engine() as engine:
        engine.apply(JobSpec("job", Writer, config=config("job")))
        engine.apply(DeploymentSpec("app", Writer, config=config("app")))
        wait_for((tmp_path / "job").exists)
        wait_for((tmp_path / "app").exists)


def test_a_replaced_or_pickled_spec_keeps_its_template():
    spec = replace(JobSpec("job", ProcessWorker, max_attempts=2), name="other")

    assert spec == JobSpec("other", AgentTemplate(ProcessWorker), max_attempts=2)
    assert pickle.loads(pickle.dumps(spec)) == spec
    assert replace(spec, template=Worker).template == AgentTemplate(Worker)


def test_a_spec_stays_frozen():
    with pytest.raises(FrozenInstanceError):
        setattr(JobSpec("job", Worker), "name", "other")


@pytest.mark.parametrize("template", [object, BaseThreadAgent, Worker.Config(), None])
def test_what_is_not_an_agent_class_is_refused(template):
    with pytest.raises(ValueError, match="agent_class|template"):
        prepare_spec(JobSpec("job", template))


@pytest.mark.parametrize("start", ["later", "", None, True])
def test_a_job_starts_in_one_of_two_ways(start):
    with pytest.raises(ValueError, match="start must be 'auto' or 'manual'"):
        prepare_spec(JobSpec("job", Worker, start=start))


class Labelled(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        label: str = "a"
        path: Path = Path("x")

    class Plugin(BaseThreadAgent.Plugin):
        size: int = 1

    def execute(self):
        super().execute()


BOUND = AgentTemplate(Labelled, config_refs={"label": ConfigMapRef("site", "label")})


def key_of(template, label="a"):
    maps = {"site": prepare_config_map(ConfigMapSpec("site", {"label": label}))}
    return prepare_spec(JobSpec("job", template), config_maps=maps).definition_key


def test_a_config_without_choices_is_the_same_as_none():
    assert key_of(AgentTemplate(Labelled, Labelled.Config())) == key_of(Labelled)


@pytest.mark.parametrize(
    "template",
    [
        Worker,
        AgentTemplate(Labelled, Labelled.Config(label="b")),
        # What only code can set, and a plugin.
        AgentTemplate(Labelled, Labelled.Config(path=Path("y"))),
        AgentTemplate(Labelled, plugin=Labelled.Plugin(size=2)),
        # The same value, from another source.
        BOUND,
    ],
)
def test_the_definition_is_what_was_applied(template):
    assert key_of(template) != key_of(Labelled)


def test_the_definition_does_not_depend_on_the_values_of_a_config_map():
    assert key_of(BOUND, "a") == key_of(BOUND, "b")


def test_a_default_drawn_at_random_is_not_a_choice():
    class Drawing(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.token = str(uuid4())

        def execute(self):
            super().execute()

    assert key_of(Drawing) == key_of(Drawing)
    # Nor beside a setting that only code can make.
    config = Drawing.Config()
    config.path = Path("y")
    template = AgentTemplate(Drawing, config)
    assert key_of(template) == key_of(template)
