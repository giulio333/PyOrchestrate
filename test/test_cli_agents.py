"""`pyorchestrate agents`, against real orchestrators."""

from collections.abc import Callable, Iterator
import json
import re

import pytest

from PyOrchestrate import DeploymentSpec, Orchestrator
from PyOrchestrate.cli import CLIApplication, OutputFormatter
from PyOrchestrate.core.agent import PeriodicProcessAgent, PeriodicThreadAgent
from PyOrchestrate.core.capabilities import ServiceError, capability
from test.test_agent_classes_command import made, running

FILE = "test_cli_agents.py"


class NotRead(ServiceError):
    """No reading yet."""

    reason = "not_read"


class Busy(ServiceError):
    reason = "busy"


class DiskMonitor(PeriodicThreadAgent):
    """Checks the free space of a disk at every interval.

    The first reading comes at once.
    """

    class Config(PeriodicThreadAgent.Config):
        path: str = "/"

    config: Config
    latest: float | None = None

    def runner(self) -> None:
        super().runner()

    @capability(description="Result of the latest disk check", errors=[NotRead, Busy])
    def status(self) -> float | None:
        return self.latest


class Sampler(PeriodicProcessAgent):
    """Reads a probe."""

    def cycle(self) -> None:  # type: ignore[misc]
        """Read one sample."""

    def runner(self) -> None:
        """Send the sample."""

    def on_stop(self) -> None:
        """Close the probe."""

    def _retry(self, times: int = 3) -> bool:
        return True


@pytest.fixture
def engine() -> Iterator[Orchestrator]:
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("system-disk", DiskMonitor, 0))
        orchestrator.apply(DeploymentSpec("temp-disk", DiskMonitor, 0))
        orchestrator.apply(DeploymentSpec("sampler", Sampler, 0))
        yield orchestrator


@pytest.fixture
def run(engine, capfd) -> Callable[..., str]:
    def execute(*arguments: str) -> str:
        address = engine.config.command_zmq_address
        capfd.readouterr()
        CLIApplication().run([*arguments, "--socket", address])
        return capfd.readouterr().out

    return execute


def test_agents_lists_the_classes(run):
    header, worst, other = run("agents").splitlines()
    assert re.split(r"\s{2,}", header) == [
        "CLASS",
        "TEMPLATE",
        "RUNS IN",
        "WORKLOADS",
        "CHECKS",
    ]
    assert re.split(r"\s{2,}", worst) == [
        "Sampler",
        "Periodic",
        "process",
        "sampler",
        "1 mistake",
    ]
    assert re.split(r"\s{2,}", other) == [
        "DiskMonitor",
        "Periodic",
        "thread",
        "system-disk, temp-disk",
        "1 tip",
    ]


def test_agents_card(run):
    card = run("agents", "DiskMonitor")
    titles = [
        "DiskMonitor",
        "Periodic agent, in a thread",
        "Checks",
        "Used by",
        "Methods PyOrchestrate calls",
        "Capabilities",
        "Settings",
        "Attributes",
    ]
    lines = card.splitlines()
    places = [lines.index(title) for title in titles]
    assert places == sorted(places)
    assert "Methods" not in lines and "Plugins" not in lines

    def line(start: str) -> str:
        return next(item for item in lines if item.strip().startswith(start))

    runner = DiskMonitor.runner.__code__.co_firstlineno
    assert f"{FILE}:{runner}" in line("runner()")
    assert "from the template" in line("setup()")
    assert "Checks the free space of a disk at every interval." in card
    assert "The first reading comes at once." in card
    assert "Add a docstring to: runner()." in card
    assert "Result of the latest disk check" in card
    assert "    raises not_read: No reading yet." in lines
    assert "    raises busy" in lines
    assert re.split(r"\s{2,}", line("path").strip()) == [
        "path",
        "str",
        "set in code",
        "Config",
    ]
    assert re.split(r"\s{2,}", line("limit").strip()) == [
        "limit",
        "int",
        "-1",
        "Looping",
    ]


def test_agents_card_of_a_class_with_a_mistake(run):
    card = run("agents", "Sampler")
    line = Sampler.cycle.__code__.co_firstlineno
    assert "Periodic agent, in a process" in card
    assert re.search(rf"mistake +cycle\(\) must not be overridden +{FILE}:{line}", card)
    assert re.search(rf"cycle\(\) +not to be overridden +{FILE}:{line}", card)
    assert re.search(r"_retry\(times: int = \.\.\.\) -> bool", card)
    # Where it runs is to be known, whatever the docstring says.
    assert re.search(
        r"on_stop\(\) .+ Close the probe\. .+ on a copy of the agent", card
    )


def test_agents_json(run, engine):
    data = json.loads(run("agents", "Sampler", "--format", "json"))
    assert data["instance"] == engine.instance_id
    assert [item["name"] for item in data["classes"]] == ["Sampler"]


def test_agents_unknown(run):
    refusal, hint = run("agents", "Ghost").splitlines()
    assert refusal == "Error: No agent class in use is called 'Ghost'"
    assert hint == "  Classes: DiskMonitor, Sampler"


def test_agents_of_the_same_name_are_told_by_their_id(run, engine):
    engine.apply(DeploymentSpec("first", made(), 0))
    engine.apply(DeploymentSpec("second", made(), 0))
    table = run("agents")
    assert "test.test_agent_classes_command.made.<locals>.Made " in table
    assert "test.test_agent_classes_command.made.<locals>.Made#2 " in table


def test_agents_none():
    response = {"status": "success", "data": {"classes": []}}
    told = OutputFormatter.format_response("agent_classes", response)
    assert told == "No agent class in use"


def test_agents_older_revision_and_class_without_description():
    broken = {
        "id": "app.Worker",
        "name": "Worker",
        "module": "app",
        "workloads": [
            {"name": "swap", "type": "deployment", "current": False},
            {"name": "once", "type": "job", "current": False},
        ],
        "error": "RuntimeError",
    }
    response = {"status": "success", "data": {"classes": [broken]}}
    table = OutputFormatter.format_response("agent_classes", response)
    assert "once (current run)" in table
    assert "swap (older revision)" in table and "cannot be described" in table
    card = OutputFormatter.format_response("agent_class", response)
    assert "Cannot be described: RuntimeError" in card


def test_status_prints_the_settings(run):
    last = run("status").splitlines()[-1]
    assert last.startswith("Run mode daemon · Commands all") and "Gateway" not in last
    data = {"run_mode": "daemon", "allowed": "production", "gateway": "127.0.0.1:8001"}
    told = OutputFormatter.format_response
    answer = {"status": "success", "data": data}
    assert "Gateway 127.0.0.1:8001" in told("status", answer)
    # An orchestrator of an earlier version does not tell them.
    answer = {"status": "success", "data": {"max_workers": 1}}
    assert "Run mode" not in told("status", answer)
