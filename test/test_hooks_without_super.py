"""The hooks of an agent work whether or not they call `super()`, and wherever."""

from pathlib import Path
import sys
from time import monotonic

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, OutcomeKind
from PyOrchestrate.agent import (
    AsyncProcessAgent,
    AsyncThreadAgent,
    BaseProcessAgent,
    BaseThreadAgent,
    ConsumerProcessAgent,
    ConsumerThreadAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
    PeriodicProcessAgent,
    PeriodicThreadAgent,
    PoolProcessAgent,
    PoolThreadAgent,
    ProgramProcessAgent,
    ProgramThreadAgent,
)
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for


class Writes:
    """Writes what happens in a file, which a process can do too."""

    config: "BaseThreadAgent.Config"

    def say(self, text: str) -> None:
        with Path(getattr(self.config, "path")).open("a") as file:
            file.write(f"{text}\n")

    def setup(self) -> None:
        self.say("setup")

    def on_close(self) -> None:
        self.say("on_close")


class BaseWork(Writes):
    def execute(self) -> None:
        self.say("work")


class AsyncWork(Writes):
    async def setup(self) -> None:  # type: ignore[override]
        self.say("setup")

    async def routine(self) -> None:
        self.say("work")

    async def on_close(self) -> None:  # type: ignore[override]
        self.say("on_close")


class LoopingWork(Writes):
    def cycle(self) -> None:
        self.say("work")


class ConsumerWork(Writes):
    def receive(self, timeout: float) -> str:
        return "work"

    def handle(self, message: str) -> None:
        self.say(message)


class PeriodicWork(Writes):
    def runner(self) -> None:
        self.say("work")


class PoolWork(Writes):
    def pre_runner(self) -> None:
        pass


class ProgramWork(Writes):
    def command(self) -> list[str]:
        code = "import sys; print('work', file=open(sys.argv[1], 'a'))"
        return [sys.executable, "-c", code, getattr(self.config, "path")]


def silent(work: type, template: type) -> type:
    """An agent whose hooks never call the template."""
    name = f"{work.__name__}{template.__name__}"
    settings = {"__annotations__": {"path": str}, "path": "", "__module__": __name__}
    config = type("Config", (getattr(template, "Config"),), settings)
    config.__qualname__ = f"{name}.Config"
    members = {"Config": config, "__module__": __name__}
    globals()[name] = made = type(name, (work, template), members)
    return made


SILENT = [
    silent(AsyncWork, AsyncThreadAgent),
    silent(AsyncWork, AsyncProcessAgent),
    silent(BaseWork, BaseThreadAgent),
    silent(BaseWork, BaseProcessAgent),
    silent(ConsumerWork, ConsumerThreadAgent),
    silent(ConsumerWork, ConsumerProcessAgent),
    silent(LoopingWork, LoopingThreadAgent),
    silent(LoopingWork, LoopingProcessAgent),
    silent(PeriodicWork, PeriodicThreadAgent),
    silent(PeriodicWork, PeriodicProcessAgent),
    silent(ProgramWork, ProgramThreadAgent),
    silent(ProgramWork, ProgramProcessAgent),
]


def run(agent: type, **settings: object):
    with running_engine() as engine:
        config = getattr(agent, "Config")(**settings)
        engine.apply(JobSpec("job", AgentTemplate(agent, config)))
        engine.join()
        return engine.workload("job")


@pytest.mark.parametrize("agent", SILENT, ids=lambda cls: cls.__name__)
def test_an_agent_works_without_super(agent, tmp_path):
    limit = {"limit": 2} if hasattr(agent.Config, "limit") else {}
    if issubclass(agent, (PeriodicThreadAgent, PeriodicProcessAgent)):
        limit["execution_interval"] = 0.01
    file = tmp_path / "said"

    job = run(agent, path=str(file), **limit)

    assert (job.result, job.reason) == (OutcomeKind.SUCCEEDED, None)
    work = ["work"] * limit.get("limit", 1)
    assert file.read_text().split() == ["setup", *work, "on_close"]


class CallsSuper(AsyncThreadAgent):
    """Calls the template before, after and around its own work."""

    async def setup(self) -> None:
        DONE.append("setup")
        await super().setup()

    async def routine(self) -> None:
        await super().routine()
        DONE.append("work")
        await super().routine()

    async def on_close(self) -> None:
        await super().on_close()
        DONE.append("on_close")


def test_an_async_agent_works_with_super():
    assert run(CallsSuper).result is OutcomeKind.SUCCEEDED
    assert DONE == ["setup", "work", "on_close"]


# What the thread agents below did, in order: each test clears it.
DONE: list[object] = []


@pytest.fixture(autouse=True)
def _clear_done():
    DONE.clear()


class Child(BaseThreadAgent):
    def execute(self) -> None:
        DONE.append("child")


class Endless(BaseThreadAgent):
    def execute(self) -> None:
        self.wait_for_stop()


class Fast(PoolThreadAgent.Config):
    execution_interval = 0.02


def alive(pool: PoolThreadAgent) -> int:
    return sum(agent.is_alive() for agent in pool.orchestrator.memory.agents)


class SilentPool(PoolThreadAgent):
    class Config(Fast):
        workloads = [JobSpec("child", Child)]

    def setup(self) -> None:
        DONE.append("setup")

    def on_close(self) -> None:
        DONE.append("on_close")


def test_a_pool_works_without_super():
    assert run(SilentPool).result is OutcomeKind.SUCCEEDED
    assert DONE == ["setup", "child", "on_close"]


class SilentProcessPool(PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        execution_interval = 0.02
        workloads = [JobSpec("child", Child)]

    def setup(self) -> None:
        pass

    def on_close(self) -> None:
        pass


def test_a_pool_in_a_process_works_without_super():
    assert run(SilentProcessPool).result is OutcomeKind.SUCCEEDED


class UsesTheOrchestrator(PoolThreadAgent):
    class Config(Fast):
        workloads = [JobSpec("child", Child)]

    def setup(self) -> None:
        DONE.append(self.orchestrator.workload("child").name)


def test_a_pool_uses_its_orchestrator_in_setup_without_super():
    assert run(UsesTheOrchestrator).result is OutcomeKind.SUCCEEDED
    assert DONE == ["child", "child"]


class PreparesFirst(PoolThreadAgent):
    Config = Fast

    def setup(self) -> None:
        self.config.workloads = [JobSpec("child", Child)]
        super().setup()


def test_what_comes_before_super_in_setup_counts():
    assert run(PreparesFirst).result is OutcomeKind.SUCCEEDED
    assert DONE == ["child"]


class SetsTheInterval(PeriodicThreadAgent):
    class Config(PeriodicThreadAgent.Config):
        execution_interval = 30
        limit = 2

    def setup(self) -> None:
        self.interval = 0.01
        super().setup()

    def runner(self) -> None:
        pass


def test_an_interval_set_before_super_counts():
    started = monotonic()
    assert run(SetsTheInterval).result is OutcomeKind.SUCCEEDED
    assert monotonic() - started < 15


class ClosesLast(PoolThreadAgent):
    class Config(Fast):
        workloads = [JobSpec("endless", Endless)]
        limit = 2

    def pre_runner(self) -> None:
        wait_for(lambda: alive(self) == 1)

    def on_close(self) -> None:
        DONE.append(alive(self))
        super().on_close()
        DONE.append(alive(self))


def test_the_children_live_until_super_in_on_close():
    assert run(ClosesLast).result is OutcomeKind.SUCCEEDED
    assert DONE == [1, 0]


class FailsToClose(PoolThreadAgent):
    class Config(Fast):
        workloads = [JobSpec("endless", Endless)]
        limit = 2

    def pre_runner(self) -> None:
        wait_for(lambda: alive(self) == 1)

    def on_close(self) -> None:
        DONE.extend(self.orchestrator.memory.agents)
        raise RuntimeError("cannot close")


def test_the_children_stop_even_if_on_close_fails():
    job = run(FailsToClose)

    assert (job.result, job.reason) == (
        OutcomeKind.FAILED,
        "RuntimeError: cannot close",
    )
    (child,) = DONE
    assert not getattr(child, "is_alive")()


class FailsInSetup(PoolThreadAgent):
    Config = Fast

    def setup(self) -> None:
        raise RuntimeError("no setup")

    def on_close(self) -> None:
        try:
            DONE.append(self.orchestrator)
        except RuntimeError as error:
            DONE.append(str(error))


def test_a_pool_that_failed_in_setup_opens_nothing_while_closing():
    assert run(FailsInSetup).reason == "RuntimeError: no setup"
    assert DONE == ["Orchestrator is not initialized"]


class WaitsForItsStop(Writes):
    def setup(self) -> None:
        pass

    def on_close(self) -> None:
        pass

    def execute(self) -> None:
        self.say(f"{getattr(self, 'stopping')} {getattr(self, 'wait_for_stop')(0.01)}")
        self.say(f"{getattr(self, 'wait_for_stop')()} {getattr(self, 'stopping')}")


WAITING = {
    template: silent(WaitsForItsStop, template)
    for template in (BaseThreadAgent, BaseProcessAgent)
}


@pytest.mark.parametrize("template", [BaseThreadAgent, BaseProcessAgent])
def test_an_agent_waits_for_its_stop(template, tmp_path):
    agent, file = WAITING[template], tmp_path / "said"
    template = AgentTemplate(agent, getattr(agent, "Config")(path=str(file)))
    with running_engine() as engine:
        engine.apply(JobSpec("job", template))
        # Only then: before, the stop could come first.
        wait_for(lambda: file.exists() and file.read_text() == "False False\n")
        engine.cancel("job")
        wait_for(lambda: engine.workload("job").result is OutcomeKind.CANCELLED)

    # The result says nothing of what the agent read: a cancelled Job has no other.
    assert file.read_text().splitlines() == ["False False", "True True"]


@pytest.mark.parametrize(
    ("gate", "before"),
    [("setup_event", []), ("execute_event", ["setup"])],
)
def test_the_gates_of_an_agent_hold_it_without_super(gate, before):
    class Gated(BaseThreadAgent):
        def setup(self) -> None:
            DONE.append("setup")

        def execute(self) -> None:
            DONE.append("execute")

    agent = Gated("gated")
    held = getattr(agent.control_events, gate)
    held.clear()
    agent.start()
    try:
        wait_for(lambda: DONE == before)
        agent.join(0.2)
        assert agent.is_alive() and DONE == before
    finally:
        held.set()
    agent.join(10)
    assert DONE == ["setup", "execute"]
