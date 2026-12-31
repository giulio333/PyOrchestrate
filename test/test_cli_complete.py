"""Completion with Tab."""

import os
from pathlib import Path
import re
import select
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
from test.processes import WINDOWS, pty
from test.submitting import free_address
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
    assert complete("cancel", f"--socket={address}", "") == ["export"]
    assert complete("cancel", f"--socket={address}", "--format", "json", "e") == [
        "export"
    ]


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
    if WINDOWS or shutil.which(shell) is None:
        pytest.skip(f"{shell} is not installed")
    path = tmp_path / "script"
    path.write_text(script(shell))
    result = subprocess.run([shell, "-n", str(path)], capture_output=True, text=True)
    assert (result.returncode, result.stderr) == (0, "")


# On Windows `bash` may be the one of WSL, another system: it sees no path of the tests.
needs_bash = pytest.mark.skipif(
    WINDOWS or shutil.which("bash") is None, reason="bash is not installed"
)


@needs_bash
def test_bash_completes(engine, tmp_path):
    program = """
    eval "$(pyorchestrate completion bash)"
    COMP_LINE="pyorchestrate scale " COMP_POINT=20; _pyorchestrate pyorchestrate ""
    printf '%s\\n' "${COMPREPLY[@]}"
    COMP_LINE="pyorchestrate wo" COMP_POINT=16; _pyorchestrate pyorchestrate wo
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


HOSTILE = "$(touch PWNED)"

# Tells the words a command was given, in place of running it.
_BASHRC = """
eval "$(pyorchestrate completion bash)"
pyorchestrate() {
    case $1 in
        __complete*) command pyorchestrate "$@" ;;
        *) printf 'GOT'; printf '<%s>' "$@"; echo ;;
    esac
}
"""


@pytest.fixture(scope="module")
def odd_names():
    """An orchestrator with names that a shell would read in its own way."""
    with running(command_zmq_address=free_address()) as orchestrator:
        for name in ("sensor", HOSTILE, "two words", "site:north"):
            orchestrator.apply(DeploymentSpec(name, AgentTemplate(Waits), 1))
        yield orchestrator


def typed_in_bash(line: str, directory: Path, address: str) -> list[str]:
    """Type a line in a real bash, and return the words its command was given."""
    (directory / "bashrc").write_text(_BASHRC)
    places = [str(Path(sys.executable).parent), os.environ["PATH"]]
    terminal, theirs = pty.openpty()
    process = subprocess.Popen(
        ["bash", "--noprofile", "--rcfile", "bashrc", "-i"],
        stdin=theirs,
        stdout=theirs,
        stderr=theirs,
        cwd=directory,
        env={
            **os.environ,
            "PATH": os.pathsep.join(places),
            "PYORCHESTRATE_SOCKET": address,
            "TERM": "dumb",
            "HISTFILE": "/dev/null",
        },
        start_new_session=True,
    )
    os.close(theirs)
    output, deadline = "", time.monotonic() + 30
    try:
        os.write(terminal, f"{line}\n".encode())
        while (found := re.search(r"GOT(<.*>)\r?\n", output)) is None:
            assert time.monotonic() < deadline, output
            if select.select([terminal], [], [], 0.1)[0]:
                output += os.read(terminal, 4096).decode(errors="replace")
        return found[1][1:-1].split("><")
    finally:
        process.kill()
        process.wait()
        os.close(terminal)


@needs_bash
@pytest.mark.parametrize(
    ("line", "words"),
    [
        ("status $\t", ["status", HOSTILE]),
        ("status tw\t", ["status", "two words"]),
        # What has nothing to quote is completed as it is.
        ("status se\t", ["status", "sensor"]),
        ("capa\t", ["capabilities"]),
        ("logs --fol\t", ["logs", "--follow"]),
        ("validate -f stag\t", ["validate", "-f", "staging.yaml"]),
    ],
)
def test_bash_takes_a_name_as_one_word(odd_names, tmp_path, line, words):
    (tmp_path / "staging.yaml").touch()
    address = odd_names.config.command_zmq_address

    assert typed_in_bash(f"pyorchestrate {line}", tmp_path, address) == words
    assert not (tmp_path / "PWNED").exists()


@needs_bash
@pytest.mark.parametrize("option", ["--socket ", "--socket="])
def test_bash_completes_after_an_address(odd_names, tmp_path, option):
    address = odd_names.config.command_zmq_address
    line = f"pyorchestrate scale {option}{address} se\t"

    words = typed_in_bash(line, tmp_path, "tcp://127.0.0.1:1")
    assert words == ["scale", *f"{option}{address}".split(), "sensor"]


@needs_bash
@pytest.mark.parametrize(
    ("line", "word"),
    [
        # Begun as the completion itself writes it.
        ("two\\ w\t", "two words"),
        ("\\$\\(to\t", HOSTILE),
        # Bash replaces only what comes after the colon.
        ("site:\t", "site:north"),
        ("site:no\t", "site:north"),
    ],
)
def test_bash_goes_on_with_a_name_already_begun(odd_names, tmp_path, line, word):
    address = odd_names.config.command_zmq_address
    words = typed_in_bash(f"pyorchestrate status {line}", tmp_path, address)
    assert words == ["status", word]


@needs_bash
@pytest.mark.parametrize(
    ("line", "words"),
    [
        ("logs --grep 'a b' se\t", ["logs", "--grep", "a b", "sensor"]),
        # What is after the cursor stays: Ctrl+B goes back by one character.
        ("status se --watch" + "\x02" * 8 + "\t", ["status", "sensor", "--watch"]),
        # A word with quotes that bash would replace in part, or an address.
        ("status 'site':\t", ["status", "site:"]),
        ('status "se\t"', ["status", "se"]),
        ('status "two w\t"', ["status", "two w"]),
        ("ps --socket tcp://127.0.0.1:55\t", ["ps", "--socket", "tcp://127.0.0.1:55"]),
        ("ps --socket=tcp://127.0.0.1:55\t", ["ps", "--socket=tcp://127.0.0.1:55"]),
    ],
)
def test_bash_leaves_the_rest_of_the_line_alone(odd_names, tmp_path, line, words):
    # Bash offers files where there is no name: with two of them it cannot choose.
    (tmp_path / "another").touch()
    address = odd_names.config.command_zmq_address
    assert typed_in_bash(f"pyorchestrate {line}", tmp_path, address) == words
