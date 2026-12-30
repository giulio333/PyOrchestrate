"""`pyorchestrate status`, with the answers of a real orchestrator."""

import json
import os
import re
import subprocess
import sys

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate._cli_screen import plain_text
from PyOrchestrate._cli_status import Refused, attempts, status_view
from PyOrchestrate.agent import BaseThreadAgent
from PyOrchestrate.cli import CLIApplication
from PyOrchestrate.core.utilities.command_handler import CommandHandler
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from test.test_agent_classes_command import running
from test.test_cli_tables import Breaks, Waits, Works
from test.test_workload_lifecycle import wait_for


class Finishes(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()


@pytest.fixture(scope="module")
def engine():
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("sensor", AgentTemplate(Waits), 2))
        orchestrator.apply(JobSpec("export", AgentTemplate(Works)))
        orchestrator.apply(JobSpec("report", AgentTemplate(Finishes)))
        orchestrator.apply(
            DeploymentSpec("viewer", AgentTemplate(Waits), 1, depends_on=["export"])
        )
        wait_for(lambda: orchestrator.workload("report").result is not None)
        orchestrator.apply(JobSpec("cleanup", AgentTemplate(Breaks)))
        wait_for(lambda: orchestrator.workload("cleanup").result is not None)
        wait_for(lambda: orchestrator.workload("sensor").available == 2)
        wait_for(lambda: orchestrator.workload("export").progress == 64)
        yield orchestrator


def asking(engine: Orchestrator, allowed: set[str] | None = None):
    handler = CommandHandler(engine, allowed_commands=allowed)

    def ask(command: str, args: list) -> dict:
        message = ServiceMessage.create_command("cli", command, args)
        return handler.execute_command_msg(message).payload

    return ask


def view(engine, name=None, allowed=None) -> str:
    return plain_text(status_view(asking(engine, allowed), name))


def cells(text: str, name: str) -> list[str]:
    row = next(line for line in text.splitlines() if re.match(rf"\W {name}  ", line))
    return re.split(r"\s{2,}", row)


def test_status_answers_what_is_going_on(engine):
    text = view(engine)
    lines = text.splitlines()

    assert lines[0] == "3 agents running"
    assert re.fullmatch(r"✕ cleanup failed at \d\d:\d\d", lines[1])
    assert lines.index("Deployments") < lines.index("Jobs")
    assert cells(text, "sensor") == ["● sensor", "2/2", "Ready"]
    assert cells(text, "viewer") == ["○ viewer", "0/1", "Waiting for export"]
    assert cells(text, "export") == ["● export", "██████░░░░", "64%", "Running"]
    assert cells(text, "cleanup") == ["✕ cleanup", "RuntimeError: disk full", "Failed"]
    assert cells(text, "report") == ["✓ report", "0 s", "Done"]
    assert lines[-1].startswith("Run mode daemon · Commands all · 3 of 5 worker slots")


def test_what_is_not_allowed_is_left_out(engine):
    text = view(engine, allowed={"status", "list_workloads"})
    assert "✕ cleanup failed" in text and "failed at" not in text

    text = view(engine, allowed={"status"})
    assert text.splitlines()[0] == "3 agents running"
    assert "list_workloads is not allowed" in text


def test_status_itself_can_be_refused(engine):
    with pytest.raises(Refused) as refused:
        view(engine, allowed={"ps"})
    assert refused.value.response["code"] == 403


def test_a_name_is_a_workload_first(engine):
    text = view(engine, "sensor")

    assert text.splitlines()[0] == "● sensor  Ready"
    replicas = {item.name for item in engine.memory.agents if "sensor" in item.name}
    assert len(replicas) == 2 and all(name in text for name in replicas)
    assert re.search(r"^\d\d:\d\d:\d\d +sensor\S* +is ready$", text, re.M)


def test_the_card_of_a_failed_job_has_its_error(engine):
    text = view(engine, "cleanup")

    assert text.splitlines()[0] == "✕ cleanup  Failed, RuntimeError: disk full"
    assert "failed, RuntimeError: disk full" in text


def test_a_name_that_is_not_a_workload_is_an_agent(engine):
    replica = next(
        item.name for item in engine.memory.agents if item.name.startswith("sensor-")
    )

    text = view(engine, replica)

    assert text.splitlines()[0] == f"● {replica}  Running"
    assert re.search(r"^Workload +sensor$", text, re.M)


def test_an_unknown_name_is_told(engine):
    with pytest.raises(Refused) as refused:
        view(engine, "ghost")
    assert refused.value.response["error"] == "No workload or agent is called 'ghost'"


def run_json(engine, capfd, *args) -> dict:
    capfd.readouterr()
    address = engine.config.command_zmq_address
    CLIApplication().run([*args, "--format", "json", "--socket", address])
    return json.loads(capfd.readouterr().out)


def test_the_json_of_an_agent_does_not_change(engine, capfd):
    ask = asking(engine)

    assert (
        run_json(engine, capfd, "status", "export") == ask("status", ["export"])["data"]
    )
    assert run_json(engine, capfd, "status").keys() == ask("status", [])["data"].keys()


def test_the_json_of_a_workload_answers_where_there_was_a_404(engine, capfd):
    data = run_json(engine, capfd, "status", "cleanup")
    assert (data["workload_type"], data["result"]) == ("job", "failed")

    assert run_json(engine, capfd, "status", "ghost")["code"] == 404


def test_the_last_attempt_of_a_workload_is_the_one_told():
    def event(seq, name, agent, t, **data):
        data = {"workload": "w", "workload_id": "1", **data}
        return {
            "seq": seq,
            "event_name": name,
            "agent": agent,
            "t_wall": t,
            "data": data,
        }

    found = attempts(
        [
            event(4, "agent_terminated", "w-2", 40, outcome="succeeded"),
            event(1, "agent_registered", "w", 10),
            event(2, "agent_terminated", "w", 20, outcome="failed", reason="no"),
            event(3, "agent_registered", "w-2", 30),
        ]
    )

    assert (found["1"].started, found["1"].ended) == (30, 40)
    assert (found["1"].outcome, found["1"].reason) == ("succeeded", None)


def test_ended_jobs_are_folded_beyond_five(engine):
    ask = asking(engine)
    job = ask("workload_status", ["report"])["data"]
    many = [{**job, "name": f"job-{n}", "workload_id": str(n)} for n in range(9)]

    def answering(command: str, args: list) -> dict:
        answer = ask(command, args)
        if command == "list_workloads":
            answer["data"]["workloads"] = many
        return answer

    text = plain_text(status_view(answering, None))
    assert len(re.findall(r"^✓ job-\d", text, re.M)) == 5
    assert "4 more ended: pyorchestrate workloads" in text


def test_an_empty_orchestrator():
    with running() as orchestrator:
        lines = view(orchestrator).splitlines()
    assert lines[:2] == ["0 agents running", "No workloads yet"]


def test_a_terminal_without_these_signs_still_gets_the_answer(engine):
    address = engine.config.command_zmq_address
    result = subprocess.run(
        [sys.executable, "-m", "PyOrchestrate.cli", "status", "--socket", address],
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert "sensor" in result.stdout and "Ready" in result.stdout
    assert result.stderr == ""
