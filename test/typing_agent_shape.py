"""Type-checked by `mypy` (listed in `[tool.mypy] files`), never run by pytest.

The annotations are shipped (`py.typed`), so the shape every page of the
documentation teaches -- an inner `Config` re-declared as `config: Config`, an
inner `Plugin` re-declared as `plugin: Plugin` -- has to type-check in a user's
project, including where the framework takes an agent class: `AgentEntry`,
`OMemory.add_agent` and the lifecycle manager all expect
`type[AgentProtocol]`.

Every hook calls `super()` first, as the conventions require: an abstract hook
whose body is trivial makes that call a `safe-super` error in annotated code.
"""

from typing import TYPE_CHECKING

from PyOrchestrate.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
    PeriodicProcessAgent,
    PeriodicThreadAgent,
    PoolProcessAgent,
    PoolThreadAgent,
)
from PyOrchestrate.core.agent import AgentProtocol
from PyOrchestrate.core.agent.base_agent import AgentPlugin
from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, WorkloadSpec
from PyOrchestrate.core.orchestrator.memory import AgentEntry


class SensorPlugin(AgentPlugin):
    pass


class Sensor(PeriodicProcessAgent):
    class Config(PeriodicProcessAgent.Config):
        threshold: int = 10

    class Plugin(PeriodicProcessAgent.Plugin):
        pass

    config: Config
    plugin: Plugin

    def runner(self) -> None:
        super().runner()


class ThreadSensor(PeriodicThreadAgent):
    class Config(PeriodicThreadAgent.Config):
        threshold: int = 10

    config: Config

    def runner(self) -> None:
        super().runner()


class Listener(LoopingProcessAgent):
    class Config(LoopingProcessAgent.Config):
        topic: str = "events"

    config: Config

    def cycle(self) -> None:
        super().cycle()


class ThreadListener(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()


class Job(BaseProcessAgent):
    class Plugin(BaseProcessAgent.Plugin):
        sensor: SensorPlugin = SensorPlugin()

    plugin: Plugin

    def execute(self) -> None:
        super().execute()


class ThreadJob(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()


class Pool(PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        workloads: list[WorkloadSpec] = []

    config: Config


if TYPE_CHECKING:
    agent_classes: list[type[AgentProtocol]] = [
        Sensor,
        ThreadSensor,
        Listener,
        ThreadListener,
        Job,
        ThreadJob,
        Pool,
        PoolThreadAgent,
    ]
    entry = AgentEntry(ThreadSensor, "sensor")
    specs: list[WorkloadSpec] = [
        JobSpec("class", Sensor),
        JobSpec("template", AgentTemplate(Sensor, Sensor.Config(threshold=5)), 2),
        DeploymentSpec("class", ThreadSensor, replicas=2),
        DeploymentSpec(name="template", template=AgentTemplate(Pool), replicas=1),
        JobSpec("inputs", Job, config=Job.Config(), plugin=Job.Plugin()),
        DeploymentSpec("inputs", Sensor, config=Sensor.Config(threshold=5)),
    ]
    # A spec made from a class still reads as a template.
    template: AgentTemplate = JobSpec("class", Sensor).template
