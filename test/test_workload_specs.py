from dataclasses import FrozenInstanceError, replace
import pickle

import pytest

from PyOrchestrate.core.agent.base_agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.workloads.spec import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    prepare_spec,
)


class Worker(BaseThreadAgent):
    def execute(self):
        super().execute()

    class Config(BaseThreadAgent.Config):
        values: list[list[int]] = [[1]]


class ProcessWorker(BaseProcessAgent):
    def execute(self):
        super().execute()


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
