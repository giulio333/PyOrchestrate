"""Completion with Tab."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    ServiceSpec,
)
from PyOrchestrate._cli_complete import SHELLS, candidates, script
from PyOrchestrate._cli_help import COMMANDS
from PyOrchestrate.cli import ArgumentParser, CLIApplication
from PyOrchestrate.core.capabilities import capability
from test.test_agent_classes_command import running
from test.test_cli_tables import Waits
from test.test_workload_lifecycle import wait_for


class Stock(Waits):
    @capability(description="What is left")
    def levels(self) -> int:
        return 1

    @capability(description="Take one", side_effects=True)
    def buy(self) -> int:
        return 0


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYORCHESTRATE_SOCKET", "tcp://127.0.0.1:1")


@pytest.fixture(scope="module")
def engine():
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("sensor", AgentTemplate(Waits), 1))
        orchestrator.apply(DeploymentSpec("stock", AgentTemplate(Stock), 1))
        orchestrator.apply(JobSpec("export", AgentTemplate(Waits)))
        orchestrator.apply_service(ServiceSpec("shop", "stock"))
        wait_for(lambda: orchestrator.workload("stock").ready == 1)
        yield orchestrator


def complete(*words: str) -> list[str]:
    return list(candidates(list(words), ArgumentParser.create_parser()))


def test_commands_and_what_they_are_for():
    assert complete("st") == ["status", "stats"]
    assert complete("") == list(COMMANDS)
    found = candidates(["log"], ArgumentParser.create_parser())
    assert found == {"logs": COMMANDS["logs"].summary}


def test_options_of_a_command():
    assert complete("logs", "--l") == ["--level", "--last"]
    assert "--follow" in complete("logs", "-")
    # Those already typed are not offered again.
    assert "--follow" not in complete("logs", "--follow", "-")
    assert complete("--v") == ["--version"]


def test_values_of_an_option():
    assert complete("ps", "--format", "") == ["table", "json"]
    assert complete("logs", "--level", "w") == ["warning"]
    assert complete("create", "--agent", "p") == ["periodic"]
    assert complete("completion", "") == ["bash", "zsh", "fish"]
    # Free text: the shell may offer files.
    assert complete("run", "-f", "") == []


def test_names_come_from_the_orchestrator(engine, monkeypatch):
    monkeypatch.setenv("PYORCHESTRATE_SOCKET", engine.config.command_zmq_address)

    assert complete("scale", "") == ["sensor", "stock"]
    assert complete("scale", "sensor", "") == []
    assert complete("run-job", "") == ["export"]
    assert complete("logs", "-f", "s") == ["sensor", "stock"]
    assert complete("logs", "--level", "info", "sen") == ["sensor"]
    assert complete("invoke", "") == ["shop"]
    assert complete("invoke", "shop", "b") == ["buy"]


def test_the_address_may_be_on_the_line(engine):
    address = engine.config.command_zmq_address
    assert complete("cancel", "--socket", address, "") == ["export"]


def test_without_an_orchestrator_it_is_quick_and_silent(capfd):
    start = time.monotonic()
    CLIApplication().run(["__complete", "scale", ""])

    assert time.monotonic() - start < 0.5
    assert capfd.readouterr() == ("", "")


@pytest.mark.parametrize("words", [[], ["nope", ""], ["logs", "ghost", "x", "y"]])
def test_a_line_that_makes_no_sense_is_silent(words, capfd):
    CLIApplication().run(["__complete", *words])
    assert capfd.readouterr().err == ""


@pytest.mark.parametrize("shell", SHELLS)
def test_the_script_is_accepted_by_the_shell(shell, tmp_path):
    if shutil.which(shell) is None:
        pytest.skip(f"{shell} is not installed")
    path = tmp_path / "script"
    path.write_text(script(shell))
    result = subprocess.run([shell, "-n", str(path)], capture_output=True, text=True)
    assert (result.returncode, result.stderr) == (0, "")


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
def test_bash_completes(engine, tmp_path):
    program = """
    eval "$(pyorchestrate completion bash)"
    COMP_WORDS=(pyorchestrate scale "") COMP_CWORD=2; _pyorchestrate
    printf '%s\\n' "${COMPREPLY[@]}"
    COMP_WORDS=(pyorchestrate wo) COMP_CWORD=1; _pyorchestrate
    printf '%s\\n' "${COMPREPLY[@]}"
    """
    places = [str(Path(sys.executable).parent), os.environ["PATH"]]
    environment = {
        **os.environ,
        "PATH": os.pathsep.join(places),
        "PYORCHESTRATE_SOCKET": engine.config.command_zmq_address,
    }
    result = subprocess.run(
        ["bash", "--norc", "-c", program],
        capture_output=True,
        text=True,
        env=environment,
        timeout=20,
    )
    assert result.stderr == ""
    assert result.stdout.split() == ["sensor", "stock", "workloads", "workload-status"]
