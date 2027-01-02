"""What each command shows, from the answers a real orchestrator gives."""

import re

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate._cli_screen import plain_text
from PyOrchestrate._cli_tables import renderable, workload_state
from PyOrchestrate.agent import BaseThreadAgent
from PyOrchestrate.core.permissions import CommandPermissions
from PyOrchestrate.core.utilities.command_handler import CommandHandler
from test.test_agent_classes_command import running
from test.test_workload_lifecycle import wait_for


class Waits(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        self.control_events.stop_event.wait()


class Breaks(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        raise RuntimeError("disk full")


class Works(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        self.report_progress(64)
        self.control_events.stop_event.wait()


@pytest.fixture
def engine():
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("sensor", AgentTemplate(Waits), 2))
        orchestrator.apply(JobSpec("cleanup", AgentTemplate(Breaks)))
        orchestrator.apply(JobSpec("export", AgentTemplate(Works)))
        orchestrator.apply(
            DeploymentSpec("viewer", AgentTemplate(Waits), 1, depends_on=["export"])
        )
        wait_for(lambda: orchestrator.workload("cleanup").result is not None)
        wait_for(lambda: orchestrator.workload("sensor").available == 2)
        wait_for(lambda: orchestrator.workload("export").progress == 64)
        yield orchestrator


def shown(engine: Orchestrator, command: str, *args) -> str:
    data = CommandHandler(engine).execute_command(command, list(args))
    return plain_text(renderable(command, data))


def cells(text: str, name: str) -> list[str]:
    row = next(line for line in text.splitlines() if re.match(rf"\W*{name}\b", line))
    return re.split(r"\s{2,}", row.strip())


def test_workloads_is_a_table_with_the_words_of_the_console(engine):
    text = shown(engine, "list_workloads")

    assert cells(text, "sensor") == ["● sensor", "Deployment", "2/2", "Ready"]
    assert cells(text, "viewer") == [
        "○ viewer",
        "Deployment",
        "0/1",
        "Waiting for export",
    ]
    assert cells(text, "cleanup") == [
        "✕ cleanup",
        "Job",
        "-",
        "Failed, RuntimeError: disk full",
    ]
    assert cells(text, "export") == ["● export", "Job", "-", "Running, 64%"]


def test_workload_status_tells_what_the_snapshot_has(engine):
    text = shown(engine, "workload_status", "viewer")

    assert text.splitlines()[0] == "○ viewer  Waiting for export"
    assert re.search(r"^Type +Deployment$", text, re.M)
    assert re.search(r"^Replicas +0 ready of 1$", text, re.M)
    assert re.search(r"^Depends on +export$", text, re.M)
    assert re.search(r"^Waiting for +export has not ended$", text, re.M)


def test_scale_says_what_was_asked(engine):
    assert shown(engine, "scale_workload", "sensor", 1) == (
        "sensor scaled to 1 replica"
    )
    assert shown(engine, "scale_workload", "sensor", 0) == (
        "sensor scaled to 0 replicas"
    )


def test_cancel_and_run_job_say_what_happens(engine):
    assert shown(engine, "run_job", "cleanup") == "Run 2 of cleanup accepted"
    assert shown(engine, "cancel_job", "export") in {
        "export is being cancelled",
        "export was cancelled",
    }


def test_ps_has_whole_names_and_one_state(engine):
    text = shown(engine, "ps")

    assert "agents running (" in text and "worker slots)" in text
    assert "IN QUEUE" not in text.upper()
    names = {item.name for item in engine.memory.agents}
    assert {line.split()[1] for line in text.splitlines()[3:]} == names
    assert cells(text, "export")[-1] == "Running"


def test_commands_has_a_column_for_each_client(engine):
    handler = CommandHandler(engine, {"cli": {"ps", "shutdown"}, "mcp": {"ps"}})
    answer = handler.execute_command("commands", [])
    lines = plain_text(renderable("commands", answer)).splitlines()

    assert lines[0] == "Commands allowed"
    assert lines[2].split() == ["CLI", "CONSOLE", "MCP"]
    rows = {line.split()[0]: line.split()[1:] for line in lines[3:]}
    assert rows["ps"] == ["✓", "✓", "✓"]
    assert rows["shutdown"] == ["✓", "✕", "✕"]
    assert rows["scale_workload"] == ["✕", "✕", "✕"]
    assert list(rows) == sorted(CommandPermissions.ALL_COMMANDS)


def test_commands_of_an_earlier_orchestrator_is_a_list(engine):
    answer = CommandHandler(engine, {"ps"}).execute_command("commands", [])
    del answer["clients"], answer["client"]
    text = plain_text(renderable("commands", answer))

    assert text.splitlines()[0] == "2 of 21 commands allowed"
    assert "✓ ps" in text and "✕ shutdown" in text


def test_history_has_whole_names_of_events(engine):
    text = shown(engine, "history", '{"agent": "cleanup"}')

    assert "agent_terminated" in text and "orchestrator" in text
    assert re.search(r"agent_error +cleanup +ERROR$", text, re.M)


@pytest.mark.parametrize(
    "result, word",
    [
        ("succeeded", "Done"),
        ("failed", "Failed"),
        ("cancelled", "Stopped"),
        ("unconfirmed", "Unconfirmed"),
    ],
)
def test_an_ended_job_is_told_by_its_result(engine, result, word):
    job = CommandHandler(engine).execute_command("workload_status", ["cleanup"])

    assert workload_state({**job, "result": result}).word == word


def test_an_older_orchestrator_does_not_tell_everything(engine):
    job = CommandHandler(engine).execute_command("workload_status", ["export"])
    for name in ("progress", "waiting_for", "depends_on", "runs_started", "start"):
        del job[name]

    assert workload_state(job).word == "Running"
    assert "export" in plain_text(renderable("workload_status", job))


def test_cancel_of_a_job_that_has_ended_does_not_say_it_is_cancelled(engine):
    assert shown(engine, "cancel_job", "cleanup") == (
        "cleanup has already ended: Failed, RuntimeError: disk full"
    )
