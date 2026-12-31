"""The commands that go on until Ctrl+C: `stats`, and `--watch`."""

import os
import pty
import re
import select
import signal
import subprocess
import sys
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator
from PyOrchestrate._cli_screen import plain_text
from PyOrchestrate._cli_tables import renderable
from PyOrchestrate.cli import ArgumentParser, CLIApplication
from test.test_agent_classes_command import running
from test.test_cli_tables import Waits
from test.test_workload_lifecycle import wait_for


@pytest.fixture(scope="module")
def engine():
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("sensor", AgentTemplate(Waits), 1))
        wait_for(lambda: orchestrator.workload("sensor").available == 1)
        yield orchestrator


def cli(engine: Orchestrator, *args: str) -> list[str]:
    command = [sys.executable, "-m", "PyOrchestrate.cli", *args]
    return [*command, "--socket", engine.config.command_zmq_address]


def default_interrupt() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)


# The cursor goes back up, and the agent is drawn again. Counting its name would not do:
# `ps` has it twice in one drawing.
REDRAWN = re.compile(r"\x1b\[\d*A.*sensor", re.DOTALL)


def redrawn_on_a_terminal(engine: Orchestrator, *args: str) -> str:
    """Run a command on a terminal until it has drawn twice, and return all it wrote."""
    terminal, theirs = pty.openpty()
    process = subprocess.Popen(
        cli(engine, *args),
        stdin=theirs,
        stdout=theirs,
        stderr=theirs,
        env={**os.environ, "TERM": "xterm-256color", "COLUMNS": "100"},
        preexec_fn=default_interrupt,
    )
    os.close(theirs)
    output, deadline = b"", time.monotonic() + 15
    try:
        while not REDRAWN.search(output.decode(errors="ignore")):
            assert time.monotonic() < deadline, output.decode(errors="ignore")
            if select.select([terminal], [], [], 0.1)[0]:
                output += os.read(terminal, 4096)
        process.send_signal(signal.SIGINT)
        # To the end, however long it takes to react.
        while select.select([terminal], [], [], 10)[0]:
            try:
                chunk = os.read(terminal, 4096)
            except OSError:  # Linux: the other side is closed
                break
            if not chunk:
                break
            output += chunk
        assert process.wait(5) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(terminal)
    return output.decode()


@pytest.mark.parametrize(
    "args", [("stats", "--interval", "0.2"), ("status", "--watch"), ("ps", "--watch")]
)
def test_a_live_command_is_redrawn_in_place(engine, args):
    output = redrawn_on_a_terminal(engine, *args)

    assert "\x1b[2J" not in output and "\x1b[H" not in output, "the screen is kept"
    assert "\x1b[?25h" in output, "the cursor is shown again"
    assert "Traceback" not in output


def test_a_pipe_keeps_every_refresh(engine):
    process = subprocess.Popen(
        cli(engine, "stats", "--interval", "0.1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=default_interrupt,
    )
    assert process.stdout is not None
    seen: list[str] = []
    while sum("sensor" in line for line in seen) < 3:
        line = process.stdout.readline()
        assert line, process.communicate()
        seen.append(line)
    process.send_signal(signal.SIGINT)
    _, errors = process.communicate(timeout=10)

    assert "\x1b" not in "".join(seen)
    assert (process.returncode, errors) == (0, "")


def stats_of(**values: object) -> dict:
    agent = {
        "name": "sampler-73e25593d3384441b4d96384780e6936",
        "alive": True,
        "lifecycle_state": "running",
        "pid": 92852,
        "uptime": "8s",
        "cpu_percent": 21.4,
        "memory_mb": 41.44,
        "memory_percent": 0.5,
        "threads": 4,
    }
    return {
        "timestamp": "2026-12-30T00:06:49.933688",
        "orchestrator": {"running_agents": 1, "max_workers": 5, "waiting_agents": 0},
        "agents": [{**agent, **values}],
    }


def test_stats_of_a_process():
    text = plain_text(renderable("stats", stats_of()))

    assert text.splitlines()[0] == "1 agent running  00:06:49"
    row = next(line for line in text.splitlines() if "sampler" in line)
    assert re.split(r"\s{2,}", row) == [
        "● sampler-…780e6936",
        "Running",
        "██░░░░░░░░",
        "21%",
        "41 MB",
        "4",
        "8s",
        "92852",
    ]
    assert "Thread agents" not in text


def test_more_than_one_core_fills_the_bar():
    text = plain_text(renderable("stats", stats_of(cpu_percent=350.0)))
    assert "██████████  350%" in text


def test_an_agent_in_a_thread_has_no_numbers_of_its_own():
    none = dict.fromkeys(
        ("uptime", "cpu_percent", "memory_mb", "memory_percent", "threads"), "N/A"
    )
    text = plain_text(renderable("stats", stats_of(pid=None, **none)))

    row = next(line for line in text.splitlines() if "sampler" in line)
    assert row.split()[2:] == ["Running", "-", "-", "-", "-", "-"]
    assert "N/A" not in text and "None" not in text
    assert "Thread agents share the process of the orchestrator" in text


@pytest.mark.parametrize("command", ["status", "ps", "workloads"])
def test_watch_does_not_go_with_json(command, capsys):
    assert ArgumentParser.create_parser().parse_args([command, "--watch"]).watch

    with pytest.raises(SystemExit) as ended:
        CLIApplication().run([command, "--watch", "--format", "json"])
    assert ended.value.code == 2
    assert "--watch does not go with --format json" in capsys.readouterr().err


def test_a_refusal_ends_a_live_command(capfd):
    with running(allowed_commands={"commands"}) as orchestrator:
        address = orchestrator.config.command_zmq_address
        capfd.readouterr()
        for args in (["stats"], ["ps", "--watch"]):
            CLIApplication().run([*args, "--socket", address])
            assert "is not allowed" in capfd.readouterr().out
