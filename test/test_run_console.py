"""What `pyorchestrate run` writes on the terminal it was started from."""

from collections.abc import Callable
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import time

from loguru import logger
import pytest

from PyOrchestrate.utilities.logguru import _agent_format
from test.processes import ask_to_end, interrupt, interruptible, needs_pty, pty
from test.submitting import free_port
from test.test_manifest_cli import (
    ask,
    cli,
    environment,
    first_line,
    running,
    wait_status,
)

AGENTS = """
from PyOrchestrate.agent import BaseProcessAgent, BaseThreadAgent


class InThread(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.logger.info("hello from a thread")
        self.logger.debug("detail of a thread")
        self.logger.info("[red] <red> {braces} a < b \\x1b[2Jcleared")
        self.control_events.stop_event.wait()


class InProcess(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.logger.info("hello from a process")
        self.control_events.stop_event.wait()


class Breaks(BaseThreadAgent):
    def execute(self):
        super().execute()
        raise RuntimeError("disk full")
"""

MANIFEST = """
version: 1
deployments:
  sensor: {agent: InThread, replicas: 1}
  collector: {agent: InProcess, replicas: 2}
  viewer: {agent: InThread, replicas: 1, dependsOn: [cleanup]}
jobs:
  cleanup: {agent: Breaks}
"""

INTERNAL = ("Config: ", "PluginManager", "Received Agent", "started successfully")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "agents.py").write_text(AGENTS)
    (tmp_path / "orchestrator.yaml").write_text(MANIFEST)
    return tmp_path


def wait_for_text(read: Callable[[], str], *texts: str) -> str:
    deadline = time.monotonic() + 20
    while not all(text in (found := read()) for text in texts):
        assert time.monotonic() < deadline, found
        time.sleep(0.05)
    return found


def errors_of(project: Path, *args: str) -> str:
    """Return the stderr of ``run`` once every agent has written."""
    errors = project / "errors.txt"
    with running(*args, cwd=project, errors=errors) as process:
        assert first_line(process) == "Manifest started"
        return wait_for_text(
            errors.read_text,
            "hello from a thread",
            "hello from a process",
            "Lifecycle failed",
        )


def test_only_the_agents_and_what_goes_wrong_are_shown(project):
    text = errors_of(project)

    assert not [line for line in text.splitlines() if any(i in line for i in INTERNAL)]
    assert "detail of a thread" in text, "a message of the agent, at any level"
    assert re.search(r"^\d\d:\d\d:\d\d  INFO      sensor +hello from a t", text, re.M)
    assert "\x1b" not in text
    # A replica in a process of its own has the same rules.
    assert re.search(r"  collector(-…[0-9a-f]{8})? +hello from a process$", text, re.M)
    # What they say is in one column, whoever says it.
    lines = [line for line in text.splitlines() if "hello from" in line]
    assert len({line.index("hello") for line in lines}) == 1


def test_a_message_is_shown_as_it_is(project):
    assert "[red] <red> {braces} a < b [2Jcleared" in errors_of(project)


@pytest.mark.parametrize("colors", [True, False])
@pytest.mark.parametrize(
    "text",
    [
        r"path C:\<name>\x",
        r"grep '\<word\>'",
        "<{name}>",
        r"\<{name}>",
        r"\\<red>",
        r"\\\</red>",
        r"\<fg #ff0000>",
        "\\<b> <red> </> {<red>} <level>{message}</level> <\\red> \\",
    ],
)
def test_what_loguru_would_read_as_a_color_is_text(text, colors):
    written: list[str] = []
    sink = logger.add(
        written.append,
        format=_agent_format,
        filter=lambda record: record["extra"].get("name") == "odd-text",
        colorize=colors,
        catch=False,
    )
    try:
        logger.bind(name="odd-text").opt(exception=ValueError(text)).error(text)
    finally:
        logger.remove(sink)

    (line,) = written
    plain = re.sub(r"\x1b\[\d+m", "", line)
    margin = " " * plain.index(text)
    assert plain.endswith(f"  {text}\n{margin}ValueError: {text}\n")


@pytest.mark.parametrize("args", [[], ["--verbose"]])
def test_a_file_has_no_colors_even_on_a_ci(project, monkeypatch, args):
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    text = errors_of(project, *args)
    # In full the message is as it was written, with what it had inside.
    assert "\x1b" not in text.replace("\x1b[2J", "")


def test_the_log_files_still_have_everything(project):
    errors_of(project)

    for name in ("sensor", "collector", "Orchestrator"):
        assert "Config: " in (project / "logs" / f"{name}.log").read_text()


def test_verbose_shows_everything(project):
    text = errors_of(project, "--verbose")

    assert all(internal in text for internal in INTERNAL)


def test_a_program_of_its_own_writes_as_before(project):
    script = (
        "from PyOrchestrate import Orchestrator, RunMode\n"
        "config = Orchestrator.Config(\n"
        "    run_mode=RunMode.STOP_ON_EMPTY, enable_command_interface=False\n"
        ")\n"
        "Orchestrator(config=config)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project,
        env=environment(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert " | DEBUG    | " in re.sub(r"\x1b\[\d+m", "", result.stderr)
    assert "Config: check_interval" in result.stderr


@needs_pty
@pytest.mark.parametrize("colors", [True, False])
def test_a_terminal_sees_what_was_started_and_how_it_goes(project, colors):
    terminal, theirs = pty.openpty()
    port = free_port()
    (project / "orchestrator.yaml").write_text(
        MANIFEST + "orchestrator:\n"
        f"  commands: {{port: {port}, allow: {{cli: development, mcp: production}}}}\n"
    )
    process = subprocess.Popen(
        cli("run"),
        cwd=project,
        env={
            **environment(),
            "TERM": "xterm-256color",
            "COLUMNS": "100",
            **({} if colors else {"NO_COLOR": "1"}),
        },
        stdin=theirs,
        stdout=theirs,
        stderr=theirs,
        **interruptible(),
    )
    os.close(theirs)
    output = b""

    def read() -> str:
        nonlocal output
        while select.select([terminal], [], [], 0)[0]:
            try:
                chunk = os.read(terminal, 4096)
            except OSError:  # Linux: the other side is closed
                break
            if not chunk:
                break
            output += chunk
        text = output.decode(errors="ignore").replace("\r", "")
        return re.sub(r"\x1b\[[\d;]*m", "", text)

    try:
        text = wait_for_text(read, "✓ Ready   sensor", "✓ Ready   collector")
        head, _, rest = text.partition("Ctrl+C")
        assert "orchestrator.yaml" in head.splitlines()[0]
        assert re.search(r"^  sensor +Deployment +1 replica *$", head, re.M)
        assert re.search(r"^  collector +Deployment +2 replicas *$", head, re.M)
        assert re.search(
            r"^  viewer +Deployment +1 replica, after cleanup *$", head, re.M
        )
        assert re.search(r"^  cleanup +Job *$", head, re.M)
        assert f"tcp://127.0.0.1:{port} (cli: development, mcp: production)" in head
        # Admitted is not ready.
        assert "✓" not in head and "Manifest started" not in text
        assert re.search(r"✕ Failed  cleanup +RuntimeError: disk full", rest)
        assert "Ready   viewer" not in rest
        assert (b"\x1b[31m" in output) is colors
        assert b"\x1b[2J" not in output, "an agent cannot clear the terminal"

        interrupt(process)
        wait_for_text(read, "Stopping the agents")
        assert process.wait(20) == 0, read()
        _, stopping, ending = read().partition("Stopping the agents")
        assert (stopping, ending.strip()) == ("Stopping the agents", "")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(terminal)


@pytest.mark.slow
@pytest.mark.parametrize("end", ["a signal", "the command"])
@pytest.mark.parametrize(
    "output", [pytest.param("a terminal", marks=needs_pty), "a pipe"]
)
def test_the_agents_go_on_when_nobody_reads_any_more(project, output, end):
    port = free_port()
    commands = f"{{port: {port}, allow: development}}"
    with (project / "orchestrator.yaml").open("a") as manifest:
        manifest.write(f"orchestrator: {{commands: {commands}}}\n")
    ours, theirs = pty.openpty() if output == "a terminal" else os.pipe()
    if output == "a pipe":
        os.close(ours)  # Before the only line a pipe is given.
    process = subprocess.Popen(
        cli("run"),
        cwd=project,
        env=environment(),
        stdin=subprocess.DEVNULL,
        stdout=theirs,
        stderr=theirs,
        start_new_session=True,
        **interruptible(),
    )
    os.close(theirs)
    try:
        wait_status(port, "sensor", ready=1)
        if output == "a terminal":
            os.close(ours)  # As when the connection it came from ends.
        ask(port, "scale_workload", "sensor", 0)
        wait_status(port, "sensor", active=0)
        ask(port, "scale_workload", "sensor", 1)
        # A replica is available some seconds after it is ready: by then the console has
        # looked many times at what changed.
        wait_status(port, "sensor", available=1)
        assert process.poll() is None

        if end == "a signal":
            ask_to_end(process)
        else:
            ask(port, "shutdown")
        assert process.wait(20) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def test_a_job_that_runs_again_is_told_again():
    from PyOrchestrate import AgentTemplate, JobSpec
    from PyOrchestrate.manifest.compiler import compile_manifest
    from PyOrchestrate.manifest.run_console import RunConsole
    from test.test_agent_classes_command import running as engine_running
    from test.test_cli_status import Finishes
    from test.test_workload_lifecycle import wait_for

    document: dict[str, object] = {"jobs": {"report": {"agent": "Finishes"}}}
    manifest = compile_manifest({"version": 1, **document}, {"Finishes": Finishes})
    console = RunConsole(Path("orchestrator.yaml"), manifest, None)
    console._watched = True
    told: list[str] = []
    with pytest.MonkeyPatch.context() as patch, engine_running() as engine:
        patch.setattr(
            "PyOrchestrate.manifest.run_console.show",
            lambda text, **options: told.append(text.plain),
        )
        engine.apply(JobSpec("report", AgentTemplate(Finishes)))
        for runs in (1, 2):
            wait_for(lambda: engine.workload("report").result is not None)
            console.follow(engine)
            console.follow(engine)
            assert len(told) == runs and "✓ Done" in told[-1]
            if runs == 1:
                engine.run_job("report")
