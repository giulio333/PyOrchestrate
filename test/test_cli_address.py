"""Which orchestrator the CLI talks to, and what it says when there is none."""

import json
import signal
import socket
import subprocess
import sys
from threading import Timer
import time

import pytest

from PyOrchestrate import _cli_address
from PyOrchestrate._cli_address import Address, answers, find_address
from PyOrchestrate.cli import CLIApplication
from test import submitting
from PyOrchestrate import AgentTemplate, DeploymentSpec
from test.test_agent_classes_command import running
from test.test_cli_tables import Waits

MANIFEST = "version: 1\norchestrator:\n  commands: {port: 5777}\n"
DEFAULT = Address("tcp://127.0.0.1:5555", "the default")


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYORCHESTRATE_SOCKET", raising=False)
    return tmp_path


@pytest.fixture
def free_port() -> int:
    return submitting.free_port()


def test_the_option_comes_first_then_the_variable_then_the_manifest(here, monkeypatch):
    (here / "orchestrator.yaml").write_text(MANIFEST)
    assert find_address(None) == Address("tcp://127.0.0.1:5777", "orchestrator.yaml")

    monkeypatch.setenv("PYORCHESTRATE_SOCKET", "tcp://127.0.0.1:5888")
    assert find_address(None) == Address("tcp://127.0.0.1:5888", "PYORCHESTRATE_SOCKET")

    given = Address("tcp://127.0.0.1:5999", "--socket")
    assert find_address("tcp://127.0.0.1:5999") == given


def test_an_empty_variable_is_not_there(here, monkeypatch):
    (here / "orchestrator.yaml").write_text(MANIFEST)
    monkeypatch.setenv("PYORCHESTRATE_SOCKET", "")

    assert find_address(None) == Address("tcp://127.0.0.1:5777", "orchestrator.yaml")


def test_without_any_of_them_it_is_the_default():
    assert find_address(None) == DEFAULT


@pytest.mark.parametrize(
    "text",
    [
        "version: 1\n",
        "version: 1\norchestrator: {maxWorkers: 2}\n",
        "orchestrator: [not, a, mapping]\n",
        "orchestrator: {commands: {port: many}}\n",
        "orchestrator: {commands: {port: true}}\n",
        "a: b: c: broken\n",
        "\x00",
    ],
)
def test_a_manifest_that_does_not_tell_is_passed_over(here, text, capsys):
    (here / "orchestrator.yaml").write_text(text)

    assert find_address(None) == DEFAULT
    assert capsys.readouterr() == ("", "")


def test_commands_without_a_port_have_the_one_of_the_manifest(here):
    (here / "orchestrator.yaml").write_text("orchestrator: {commands: {}}\n")

    assert find_address(None) == Address(DEFAULT.url, "orchestrator.yaml")


def test_without_pyyaml_the_manifest_is_passed_over(here, monkeypatch):
    (here / "orchestrator.yaml").write_text(MANIFEST)
    monkeypatch.setitem(sys.modules, "yaml", None)
    monkeypatch.delitem(
        sys.modules, "PyOrchestrate.manifest.strict_yaml", raising=False
    )

    assert find_address(None) == DEFAULT


def test_nobody_answers_on_a_free_port(free_port):
    start = time.monotonic()

    assert not answers(f"tcp://127.0.0.1:{free_port}", 0.3)
    assert time.monotonic() - start < 1


def test_an_orchestrator_that_is_starting_is_waited_for(free_port):
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", free_port))
        opening = Timer(0.3, server.listen)
        opening.start()
        try:
            assert answers(f"tcp://127.0.0.1:{free_port}")
        finally:
            opening.join()


def test_an_address_that_cannot_be_probed_is_left_to_zeromq():
    assert answers("ipc:///tmp/none", 0.1)
    assert answers("tcp://nowhere", 0.1)


def cli(*args: str, cwd) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "PyOrchestrate.cli", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.parametrize("command", [["status"], ["invoke", "a", "b"]])
def test_no_orchestrator_is_told_soon_with_what_to_do(here, free_port, command):
    manifest = MANIFEST.replace("5777", str(free_port))
    (here / "orchestrator.yaml").write_text(manifest)
    start = time.monotonic()

    output = cli(*command, cwd=here).stdout

    assert time.monotonic() - start < 4
    assert output.splitlines()[0] == (
        f"Error: No orchestrator answers at tcp://127.0.0.1:{free_port} "
        "(from orchestrator.yaml)"
    )
    assert "pyorchestrate run" in output
    assert "--socket" in output and "PYORCHESTRATE_SOCKET" in output
    assert "enable_command_interface=True" in output


def test_ctrl_c_while_it_looks_for_the_orchestrator_is_silent(here, free_port):
    process = subprocess.Popen(
        [sys.executable, "-m", "PyOrchestrate.cli", "stats"]
        + ["--socket", f"tcp://127.0.0.1:{free_port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    time.sleep(0.6)
    process.send_signal(signal.SIGINT)
    assert process.communicate(timeout=10) == ("", "")
    assert process.returncode == 130


@pytest.mark.parametrize("command", [["--version"], ["validate"], ["--help"]])
def test_a_pipe_already_closed_is_silent(here, command):
    program = [sys.executable, "-m", "PyOrchestrate.cli", *command]
    process = subprocess.Popen(program, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdout and process.stderr
    process.stdout.close()
    errors = process.stderr.read()
    process.stderr.close()
    assert process.wait(10) in (0, 1)
    assert b"Exception ignored" not in errors and b"Traceback" not in errors


def test_a_command_finds_the_orchestrator_of_the_manifest(here, free_port):
    manifest = MANIFEST.replace("5777", str(free_port))
    (here / "orchestrator.yaml").write_text(manifest)
    address = f"tcp://127.0.0.1:{free_port}"

    with running(command_zmq_address=address):
        assert "0 of 0 agents running" in cli("ps", cwd=here).stdout


EMPTY = "Error: The address given with --socket is empty\n"


@pytest.mark.parametrize("given", [["--socket", ""], ["--socket="]])
def test_an_empty_address_reaches_nobody_else(here, free_port, given):
    manifest = MANIFEST.replace("5777", str(free_port))
    (here / "orchestrator.yaml").write_text(manifest)

    with running(command_zmq_address=f"tcp://127.0.0.1:{free_port}") as engine:
        engine.apply(DeploymentSpec("sensor", AgentTemplate(Waits), 1))

        assert cli("scale", "sensor", "3", *given, cwd=here).stdout == EMPTY
        assert cli("shutdown", *given, cwd=here).stdout == EMPTY
        applied = cli("apply", *given, cwd=here)
        assert (applied.returncode, applied.stderr) == (1, EMPTY)
        # A missing name asks for those that there are, to nobody here.
        assert "sensor" not in cli("scale", *given, cwd=here).stderr

        # A command that reached it would have been carried out before this one.
        assert "sensor" in cli("workloads", cwd=here).stdout
        assert engine.workload("sensor").desired_replicas == 1


@pytest.fixture(scope="module")
def elsewhere():
    """The orchestrator that takes the place of the one at the default address."""
    with running(command_zmq_address=submitting.free_address()) as orchestrator:
        yield orchestrator.config.command_zmq_address


@pytest.fixture
def run(elsewhere, monkeypatch, capfd):
    port = int(elsewhere.rpartition(":")[2])
    monkeypatch.setattr(_cli_address, "DEFAULT_PORT", port)

    def execute(*args: str) -> tuple[str, str]:
        capfd.readouterr()
        try:
            CLIApplication().run(list(args))
        except SystemExit:
            pass
        return capfd.readouterr()

    return execute


def warning(address: str, why: str) -> str:
    return f"Warning: using {address}, not the port in {why}\n"


PORT = "orchestrator: {commands: {port: %s}}\n"
WHOLE = "orchestrator.commands.port: must be a whole number"


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("version: 1\nversion: 1\n", "line 2, column 1: duplicate key 'version'"),
        ("orchestrator:\n\tcommands: {}\n", "line 2, column 1: found character"),
        (PORT % '"6001"', WHOLE),
        (PORT % "6001.0", WHOLE),
        (PORT % "true", WHOLE),
        (
            "orchestrator: {commands: 6001}\n",
            "orchestrator.commands: must be a mapping",
        ),
        ("", "the document must be a mapping"),
    ],
)
def test_a_manifest_that_cannot_give_the_port_is_told(here, elsewhere, run, text, why):
    (here / "orchestrator.yaml").write_text(text)

    out, err = run("ps", "--format", "json")

    assert json.loads(out)["agents"] == []
    assert err.startswith(warning(elsewhere, f"orchestrator.yaml: {why}")[:-1])
    assert err.count("\n") == 1


def test_a_manifest_that_needs_pyyaml_is_told(here, elsewhere, run, monkeypatch):
    (here / "orchestrator.yaml").write_text(MANIFEST)
    monkeypatch.setitem(sys.modules, "yaml", None)
    monkeypatch.delitem(
        sys.modules, "PyOrchestrate.manifest.strict_yaml", raising=False
    )

    out, err = run("ps", "--format", "json")

    assert json.loads(out)["agents"] == []
    why = "orchestrator.yaml: reading a manifest requires the 'manifest' extra"
    assert err.startswith(warning(elsewhere, why)[:-1])
    assert err.count("\n") == 1


def test_apply_tells_of_the_file_it_was_given(here, elsewhere, run):
    (here / "staging.yaml").write_text(PORT % '"6001"')

    _, err = run("apply", "-f", "staging.yaml")

    assert err.startswith(warning(elsewhere, f"staging.yaml: {WHOLE}"))


@pytest.mark.parametrize(
    "text",
    [None, "version: 1\n", "orchestrator: {}\n", "orchestrator: {commands: {}}\n"],
)
def test_nothing_is_told_of_a_manifest_that_is_not_wrong(here, run, text):
    if text is not None:
        (here / "orchestrator.yaml").write_text(text)

    out, err = run("ps")

    assert "0 of 0 agents running" in out
    assert err == ""


@pytest.mark.parametrize("source", ["option", "variable"])
def test_nothing_is_told_of_a_manifest_that_is_not_needed(
    here, elsewhere, run, monkeypatch, source
):
    (here / "orchestrator.yaml").write_text(PORT % "many")
    if source == "variable":
        monkeypatch.setenv("PYORCHESTRATE_SOCKET", elsewhere)

    out, err = run("ps", *(["--socket", elsewhere] if source == "option" else []))

    assert "0 of 0 agents running" in out
    assert err == ""


@pytest.mark.parametrize(
    "words",
    [[], ["__complete", "scale", ""], ["__complete_line", "x scale "], ["scale"]],
)
def test_what_is_only_a_help_does_not_tell_of_the_manifest(here, run, words):
    (here / "orchestrator.yaml").write_text(PORT % "many")

    assert "Warning" not in run(*words)[1]
