"""The help of the CLI, and the errors that say how to go on."""

import argparse
from pathlib import Path
import re
import shlex
import socket
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, ServiceSpec
from PyOrchestrate._cli_help import COMMANDS, overview, page_of
from PyOrchestrate._cli_names import nearest
from PyOrchestrate._cli_screen import plain_text
from PyOrchestrate.cli import ArgumentParser, CLIApplication
from test.test_agent_classes_command import running
from test.test_cli_complete import Stock
from test.test_cli_tables import Waits
from test.test_workload_lifecycle import wait_for

DOCS = Path(__file__).resolve().parent.parent / "docs"


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    """A directory without a manifest, and an address where nobody answers."""
    monkeypatch.chdir(tmp_path)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setenv("PYORCHESTRATE_SOCKET", f"tcp://127.0.0.1:{port}")
    return tmp_path


@pytest.fixture(scope="module")
def engine():
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("sensor", AgentTemplate(Waits), 2))
        orchestrator.apply(JobSpec("export", AgentTemplate(Waits)))
        wait_for(lambda: orchestrator.workload("sensor").available == 2)
        yield orchestrator


@pytest.fixture
def run(capfd):
    def execute(*args: str) -> tuple[str, str, int]:
        capfd.readouterr()
        code = 0
        try:
            CLIApplication().run(list(args))
        except SystemExit as ended:
            code = int(ended.code or 0)
        out, err = capfd.readouterr()
        return out, err, code

    return execute


def parsers() -> dict[str, argparse.ArgumentParser]:
    parser = ArgumentParser.create_parser()
    (action,) = (
        item for item in parser._actions if isinstance(item, argparse._SubParsersAction)
    )
    return {name: item for name, item in action.choices.items() if name[0] != "_"}


def test_every_command_has_its_help_and_nothing_else_has():
    assert parsers().keys() == COMMANDS.keys()


@pytest.mark.parametrize("name", COMMANDS)
def test_the_examples_are_commands_that_work(name, capsys):
    assert COMMANDS[name].examples
    for example, meaning in COMMANDS[name].examples:
        program, *arguments = shlex.split(example)
        assert program == "pyorchestrate" and arguments[0] == name and meaning
        # A mistake would end the test with SystemExit.
        ArgumentParser.create_parser().parse_args(arguments)


def anchors(page: str) -> set[str]:
    titles = re.findall(r"^#+ (.+)$", (DOCS / f"{page}.mdx").read_text(), re.M)
    return {re.sub(r"[^a-z0-9 -]", "", t.lower()).replace(" ", "-") for t in titles}


@pytest.mark.parametrize("name", COMMANDS)
def test_the_help_links_to_a_section_that_exists(name):
    page, _, anchor = page_of(name).lstrip("/").partition("#")
    assert not anchor or anchor in anchors(page)


@pytest.mark.parametrize("name, parser", parsers().items())
def test_every_argument_is_explained(name, parser):
    assert [a.dest for a in parser._actions if not a.help] == []


@pytest.mark.parametrize("ask", [["logs", "--help"], ["logs", "-h"]])
def test_the_help_of_a_command_starts_from_examples(run, ask):
    out, err, code = run(*ask)
    lines = out.splitlines()

    assert (err, code) == ("", 0)
    assert lines[0] == COMMANDS["logs"].summary
    assert "pyorchestrate logs [WORKLOAD] [options]" in lines[2]
    places = [lines.index(title) for title in ("Examples", "Options", "Connection")]
    assert places == sorted(places)
    options = "\n".join(lines[places[1] : places[2]])
    assert "-f, --follow" in options and "--level LEVEL" in options
    assert "--format table|json" in options and "--socket" not in options
    assert "(default: 50)" in options
    assert "--socket ADDRESS" in "\n".join(lines[places[2] :])
    assert lines[-1].endswith("mintlify.app/cli/runtime-commands#logs")


@pytest.mark.parametrize("ask", [[], ["--help"], ["-h"]])
def test_alone_it_shows_the_commands_by_purpose(run, ask):
    out, _, code = run(*ask)
    lines = [line.strip() for line in out.splitlines()]

    assert code == 0
    places = [lines.index(title) for title in ("Project", "Observe", "Act")]
    assert places == sorted(places)
    assert all(name in out for name in COMMANDS)
    assert out.count("pyorchestrate create") == 1


def test_the_next_step_depends_on_the_directory(here, engine, monkeypatch):
    assert "pyorchestrate create" in plain_text(overview(here))

    (here / "orchestrator.yaml").write_text("version: 1\n")
    text = plain_text(overview(here))
    assert text.splitlines()[-1].endswith("pyorchestrate run")

    with running(command_zmq_address="tcp://127.0.0.1:5791"):
        monkeypatch.setenv("PYORCHESTRATE_SOCKET", "tcp://127.0.0.1:5791")
        text = plain_text(overview(here))
    assert text.splitlines()[-1].endswith("pyorchestrate status")


@pytest.mark.parametrize(
    "typed, meant",
    [("statsu", "stats"), ("log", "logs"), ("workload", "workloads"), ("xyz", None)],
)
def test_a_misspelled_command(run, typed, meant):
    out, err, code = run(typed)
    lines = err.splitlines()

    assert (out, code) == ("", 2)
    assert lines[0] == f"Error: Unknown command: {typed}"
    expected = f"Did you mean {meant}?" if meant else "See them all: pyorchestrate"
    assert lines[1].strip() == expected
    assert len(lines) == 2


def test_the_names_are_shown_when_one_is_missing(run, engine):
    address = engine.config.command_zmq_address
    _, err, code = run("scale", "--socket", address)
    lines = [line.strip() for line in err.splitlines()]

    assert code == 2
    assert "DEPLOYMENT, REPLICAS" in lines[0]
    assert "pyorchestrate scale DEPLOYMENT REPLICAS [options]" in lines[1]
    assert lines[2].split(maxsplit=1)[1] == "sensor (2)"

    _, err, _ = run("cancel", f"--socket={address}")
    assert "export" in err and "sensor" not in err


def test_without_an_orchestrator_there_is_only_the_usage(run):
    start = time.monotonic()
    _, err, code = run("scale")

    assert time.monotonic() - start < 1
    assert code == 2 and len(err.splitlines()) == 2


def test_an_invalid_value_does_not_list_the_names(run, engine):
    _, err, code = run(
        "scale", "sensor", "three", "--socket", engine.config.command_zmq_address
    )
    assert code == 2 and "three" in err and "sensor (2)" not in err


@pytest.mark.parametrize(
    "command",
    [
        ["status", "sensr"],
        ["workload-status", "sensr"],
        ["scale", "sensr", "1"],
        ["logs", "sensr"],
    ],
)
def test_a_misspelled_workload(run, engine, command):
    out, _, _ = run(*command, "--socket", engine.config.command_zmq_address)

    assert "'sensr'" in out.splitlines()[0]
    assert out.splitlines()[1].strip() == "Did you mean sensor?"


def test_a_name_like_no_other_lists_those_there_are(run, engine):
    out, _, _ = run("run-job", "zzz", "--socket", engine.config.command_zmq_address)

    assert out.splitlines()[1].split(maxsplit=1) == ["Jobs:", "export"]


def test_json_errors_have_no_hints(run, engine):
    out, _, _ = run(
        *("status", "sensr", "--format", "json"),
        *("--socket", engine.config.command_zmq_address),
    )
    assert out.lstrip().startswith("{") and "Did you mean" not in out


def test_nearest():
    assert nearest("sensro", ["export", "sensor"]) == "sensor"
    assert nearest("q", ["export", "sensor"]) is None


def test_invoke_without_names_lists_what_there_is(run):
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("stock", AgentTemplate(Stock), 1))
        orchestrator.apply_service(ServiceSpec("shop", "stock"))
        wait_for(lambda: orchestrator.workload("stock").ready == 1)
        socket = ("--socket", orchestrator.config.command_zmq_address)

        assert run("invoke", *socket)[1].splitlines()[2] == "  Services: shop"
        lines = run("invoke", "shop", "--format", "json", *socket)[1].splitlines()
        assert lines[2] == "  Capabilities: levels, buy"
