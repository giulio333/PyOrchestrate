"""`pyorchestrate create` as a real process, on a terminal and without one."""

import os
from pathlib import Path
import select
import signal
import subprocess
import time

import pytest

from PyOrchestrate.scaffold.project import ProjectOptions, render
from test.processes import WINDOWS, needs_pty, pty
from test.test_manifest_cli import cli, environment, run_cli
from test.test_scaffold import contents

PROMPT = b"]: "


def _take_terminal() -> None:
    import fcntl
    import termios

    # Ctrl+C is a signal only from the terminal that controls the session, and a
    # shell makes what it runs in the background ignore it.
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def converse(cwd: Path, *args: str, answers: list[str]) -> tuple[int, str]:
    """Run ``create`` on a terminal, answering each question when it appears."""
    terminal, theirs = pty.openpty()
    process = subprocess.Popen(
        cli("create", *args),
        cwd=cwd,
        env=environment(),
        stdin=theirs,
        stdout=theirs,
        stderr=theirs,
        start_new_session=True,
        preexec_fn=_take_terminal,
    )
    os.close(theirs)
    pending, output, answered = list(answers), b"", 0
    deadline = time.monotonic() + 20
    try:
        while time.monotonic() < deadline:
            if select.select([terminal], [], [], 0.1)[0]:
                try:
                    chunk = os.read(terminal, 4096)
                except OSError:  # Linux: the other side is closed
                    break
                if not chunk:
                    break
                output += chunk
            if output[answered:].endswith(PROMPT):
                assert pending, f"unexpected question: {output.decode()}"
                answered = len(output)
                answer = pending.pop(0)
                control = answer in ("\x03", "\x04")
                if control:
                    # A signal between the prompt and the read behind it is only
                    # noticed at the next key: nobody is that fast but a test.
                    time.sleep(0.3)
                os.write(terminal, (answer if control else f"{answer}\n").encode())
        else:
            raise AssertionError(f"still running: {output.decode()}")
        assert not pending, f"never asked for: {pending}"
        return process.wait(5), output.decode()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(terminal)


@needs_pty
def test_enter_accepts_every_default(tmp_path):
    status, output = converse(tmp_path, answers=[""] * 6)

    assert status == 0, output
    assert contents(tmp_path / "my_project") == render(ProjectOptions())


@needs_pty
def test_answers_choose_the_project(tmp_path):
    answers = ["weather", "2", "2", "y", "2", "n"]

    status, output = converse(tmp_path, answers=answers)

    assert status == 0, output
    chosen = ProjectOptions(
        *("weather", "python", "looping", True, "production"), full=False
    )
    assert contents(tmp_path / "weather") == render(chosen)


@needs_pty
def test_wrong_answer_repeats_the_question(tmp_path):
    answers = ["", "9", "x", "1", "", "maybe", "n", "", ""]

    status, output = converse(tmp_path, answers=answers)

    assert status == 0, output
    assert output.count("Choice [1]: ") == 5
    assert output.count("over HTTP") == 2
    assert contents(tmp_path / "my_project") == render(ProjectOptions())


@needs_pty
def test_run_once_skips_the_gateway(tmp_path):
    status, output = converse(tmp_path, answers=["", "", "3", "", ""])

    assert status == 0, output
    assert "over HTTP" not in output
    assert "jobs:" in (tmp_path / "my_project/orchestrator.yaml").read_text()


@needs_pty
def test_gateway_argument_hides_run_once(tmp_path):
    status, output = converse(tmp_path, "--gateway", answers=["", "", "", "", ""])

    assert status == 0, output
    assert "once" not in output
    chosen = ProjectOptions(gateway=True)
    assert contents(tmp_path / "my_project") == render(chosen)


@needs_pty
def test_arguments_skip_their_questions(tmp_path):
    arguments = ("demo", "--template", "python")

    status, output = converse(tmp_path, *arguments, answers=[""] * 4)

    assert status == 0, output
    chosen = ProjectOptions(name="demo", template="python")
    assert contents(tmp_path / "demo") == render(chosen)


@needs_pty
def test_yes_asks_nothing_on_a_terminal(tmp_path):
    status, output = converse(tmp_path, "demo", "--yes", answers=[])

    assert status == 0, output
    assert contents(tmp_path / "demo") == render(ProjectOptions(name="demo"))


@pytest.mark.parametrize("key, expected", [("\x03", 130), ("\x04", 1)])
@needs_pty
def test_ctrl_c_and_end_of_input_write_nothing(tmp_path, key, expected):
    status, output = converse(tmp_path, answers=["demo", "", key])

    assert status == expected
    assert "Nothing was written" in output and "Traceback" not in output
    assert list(tmp_path.iterdir()) == []


def test_without_a_terminal_nothing_is_asked(tmp_path):
    result = run_cli("create", cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert "[" not in result.stdout
    assert contents(tmp_path / "my_project") == render(ProjectOptions())


@needs_pty
def test_piped_output_asks_nothing(tmp_path):
    ours, theirs = pty.openpty()
    try:
        result = subprocess.run(
            cli("create", "demo"),
            cwd=tmp_path,
            env=environment(),
            stdin=theirs,
            capture_output=True,
            text=True,
            timeout=20,
        )
    finally:
        os.close(ours)
        os.close(theirs)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "demo" / "orchestrator.yaml").exists()


@pytest.mark.parametrize(
    "arguments",
    [
        ("--agent", "base", "--gateway"),
        ("--gateway", "--port", "8001"),
        ("--full", "--minimal"),
        ("--port", "0"),
        ("--agent", "pool"),
    ],
)
def test_wrong_arguments_are_a_usage_error(tmp_path, arguments):
    result = run_cli("create", "demo", *arguments, cwd=tmp_path)

    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_arguments_reach_the_project(tmp_path):
    result = run_cli(
        *("create", "apps/demo", "--template", "python", "--agent", "looping"),
        *("--gateway", "--allow", "read_only", "--port", "5560", "--minimal"),
        cwd=tmp_path,
    )

    assert result.returncode == 0, result.stderr
    chosen = ProjectOptions(
        *("demo", "python", "looping", True, "read_only", 5560), full=False
    )
    assert contents(tmp_path / "apps" / "demo") == render(chosen)
    assert f"cd {Path('apps/demo')}\n" in result.stdout
    assert "python starter.py\n" in result.stdout


@pytest.mark.skipif(WINDOWS, reason="cmd cannot close the input of a program")
def test_closed_input_asks_nothing(tmp_path):
    command = " ".join(cli("create", "demo", "<&-"))

    result = subprocess.run(
        command, shell=True, cwd=tmp_path, env=environment(), capture_output=True
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "demo" / "orchestrator.yaml").exists()


@needs_pty
def test_home_is_expanded_at_the_question(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    status, output = converse(tmp_path, answers=["~/demo"] + [""] * 5)

    assert status == 0, output
    assert (tmp_path / "home" / "demo" / "orchestrator.yaml").exists()
    assert not (tmp_path / "~").exists()


@needs_pty
def test_gateway_is_not_offered_on_a_port_already_taken(tmp_path):
    status, output = converse(tmp_path, "--port", "8001", answers=[""] * 5)

    assert status == 0, output
    assert "over HTTP" not in output


def test_a_job_is_followed_with_workloads(tmp_path):
    result = run_cli("create", "demo", "--agent", "base", cwd=tmp_path)

    # The Job has ended by then: `ps` would show nothing.
    assert "pyorchestrate workloads\n" in result.stdout
    assert "pyorchestrate ps" not in result.stdout


def test_kept_pyproject_is_told_what_it_lacks(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\n")

    result = run_cli("create", ".", cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert '"pyorchestrate-framework[manifest]"' in result.stdout
    assert 'pythonpath = ["."]' in result.stdout


def test_create_in_the_current_directory(tmp_path):
    project = tmp_path / "weather"
    project.mkdir()
    (project / "README.md").write_text("mine")

    result = run_cli("create", ".", "--yes", cwd=project)

    assert result.returncode == 0, result.stderr
    assert 'name = "weather"' in (project / "pyproject.toml").read_text()
    assert "cd " not in result.stdout
    assert "README.md" in result.stdout  # left as it was
    assert "pyorchestrate run\n" in result.stdout


def test_conflict_lists_the_files(tmp_path):
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "hello.py").write_text("mine")
    (tmp_path / "orchestrator.yaml").write_text("mine")

    result = run_cli("create", ".", cwd=tmp_path)

    assert result.returncode == 1
    assert "agents/hello.py" in result.stderr
    assert "orchestrator.yaml" in result.stderr
    assert not (tmp_path / "README.md").exists()


def test_unusable_directory_is_an_error_without_a_traceback(tmp_path):
    (tmp_path / "demo").write_text("a file")

    result = run_cli("create", "demo", cwd=tmp_path)

    assert result.returncode == 1
    assert "Error: " in result.stderr and "Traceback" not in result.stderr


def test_missing_extra_is_shown_before_the_start(tmp_path):
    # Hides PyYAML from the look-up: the tests always have it installed.
    code = (
        "import importlib.util, sys\n"
        "real = importlib.util.find_spec\n"
        "importlib.util.find_spec = "
        "lambda name, *a: None if name == 'yaml' else real(name, *a)\n"
        "from PyOrchestrate.cli import main\n"
        "sys.argv = ['pyorchestrate', 'create', 'demo']\n"
        "main()\n"
    )
    result = subprocess.run(
        [cli()[0], "-c", code],
        cwd=tmp_path,
        env=environment(),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    install = result.stdout.index('pip install "pyorchestrate-framework[manifest]"')
    sync = result.stdout.index("uv sync")
    # `uv sync` fills the .venv of the project, not the environment in use.
    activate = result.stdout.index("source .venv/bin/activate")
    assert install < sync < activate < result.stdout.index("pyorchestrate run")
