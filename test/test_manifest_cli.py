"""`pyorchestrate validate` and `run`, as real processes on real ports."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
import json
import multiprocessing
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from PyOrchestrate.client import request
from PyOrchestrate.manifest.commands import load_agents
from PyOrchestrate.manifest.yaml_loader import ManifestError

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "yaml_manifest" / "orchestrator.yaml"
EXAMPLE_AGENTS = ("--agents", "agents", "--app-dir", str(EXAMPLE.parent))

AGENTS_MODULE = """
from abc import abstractmethod
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent, LoopingThreadAgent


class Worker(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Base(BaseThreadAgent):
    @abstractmethod
    def work(self): ...


class NotAnAgent:
    pass


NAMED = {"stable-name": Worker}
WRONG = {"stable-name": NotAnAgent}
"""

# Imported only by a CLI subprocess: the start method is global to a process.
FORKED_MODULE = """
import multiprocessing
import time
from PyOrchestrate.core.agent import BaseProcessAgent

if "fork" in multiprocessing.get_all_start_methods():
    # Linux's default before Python 3.14: children inherit the signal handlers.
    multiprocessing.set_start_method("fork", force=True)


class Worker(BaseProcessAgent):
    def execute(self):
        super().execute()
        while True:
            time.sleep(1)
"""
COOPERATIVE_MODULE = """
import multiprocessing
import os
from pathlib import Path
from PyOrchestrate.core.agent import BaseProcessAgent

multiprocessing.set_start_method(os.environ["START_METHOD"], force=True)


class Worker(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()
        Path("finished").touch()

    def on_stop(self):
        super().on_stop()
        Path("stopped").touch()
"""

STUCK_MODULE = """
import time
from PyOrchestrate.core.agent import BaseThreadAgent


class Worker(BaseThreadAgent):
    def execute(self):
        super().execute()
        while True:
            time.sleep(1)
"""


WORKER = """
version: 1
deployments:
  workers: {agent: Worker, replicas: 1}
"""


def cli(*args: str) -> list[str]:
    return [sys.executable, "-m", "PyOrchestrate.cli", *args]


def environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    # The package comes from the checkout; the agents module must not.
    env["PYTHONSAFEPATH"] = "1"
    return env


def run_cli(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cli(*args),
        cwd=cwd,
        env=environment(),
        capture_output=True,
        text=True,
        timeout=60,
    )


@contextmanager
def running(*args: str, cwd: Path = ROOT) -> Iterator[subprocess.Popen[str]]:
    """Start the CLI and always leave no process behind."""
    process = subprocess.Popen(
        cli("run", *args),
        cwd=cwd,
        env=environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)  # agents left by a failure
        assert process.stdout is not None
        process.stdout.close()


def first_line(process: subprocess.Popen[str]) -> str:
    assert process.stdout is not None
    return process.stdout.readline().strip()


@contextmanager
def listener() -> Iterator[int]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        yield sock.getsockname()[1]


def free_port() -> int:
    with listener() as port:
        return port


def assert_bindable(port: int) -> None:
    with socket.socket() as sock:
        # Connections just closed may linger in TIME_WAIT; a listener may not.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen()


def wait_ready(port: int, workload: str, count: int) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        answer = request(
            f"tcp://127.0.0.1:{port}",
            "workload_status",
            [workload],
            sender="test",
            timeout=5,
        )
        data = answer.get("data") or {}
        if data.get("ready") == count:
            return data
        time.sleep(0.1)
    raise AssertionError(f"{workload} did not reach {count} ready replicas")


def example_copy(tmp_path: Path, gateway_port: int) -> Path:
    text = EXAMPLE.read_text()
    assert "port: 8001" in text and "min_free_percent: 10.0" in text
    text = text.replace("port: 8001", f"port: {gateway_port}")
    path = tmp_path / "app.yaml"
    path.write_text(text.replace("min_free_percent: 10.0", "min_free_percent: 100.0"))
    return path


def agents_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "app"
    folder.mkdir()
    (folder / "manifest_agents.py").write_text(AGENTS_MODULE)
    (folder / "forked_agents.py").write_text(FORKED_MODULE)
    (folder / "cooperative_agents.py").write_text(COOPERATIVE_MODULE)
    (folder / "stuck_agents.py").write_text(STUCK_MODULE)
    (folder / "exiting_agents.py").write_text("import sys; sys.exit(0)")
    (folder / "empty_agents.py").write_text("from manifest_agents import Worker\n")
    (folder / "app.yaml").write_text(WORKER)
    return folder


@pytest.fixture
def clean_imports():
    path, modules = list(sys.path), set(sys.modules)
    yield
    sys.path[:] = path
    for name in set(sys.modules) - modules:
        del sys.modules[name]


def test_module_exposes_its_own_concrete_agents(tmp_path, clean_imports):
    folder = agents_dir(tmp_path)

    agents = load_agents("manifest_agents", app_dir=folder)
    assert list(agents) == ["Worker"]
    named = load_agents("manifest_agents:NAMED", app_dir=folder)
    assert dict(named) == {"stable-name": agents["Worker"]}


@pytest.mark.parametrize(
    "reference",
    [
        "exiting_agents",
        *("absent_module", "empty_agents", "manifest_agents:ABSENT"),
        *("manifest_agents:Worker", "manifest_agents:WRONG", "", ":NAMED", ".x"),
        "manifest_agents:",
    ],
)
def test_unusable_agents_reference_is_a_manifest_error(
    tmp_path, clean_imports, reference
):
    with pytest.raises(ManifestError, match="--agents"):
        load_agents(reference, app_dir=agents_dir(tmp_path))


def test_validate_and_run_reject_before_startup(tmp_path):
    with listener() as busy:
        valid = example_copy(tmp_path, busy)
        checked = run_cli("validate", "-f", str(valid), *EXAMPLE_AGENTS)
        assert (checked.returncode, checked.stdout) == (0, "Manifest valid\n")

        text = valid.read_text()
        broken = tmp_path / "broken.yaml"
        broken.write_text(
            text.replace(
                "services:",
                "  second: {agent: DiskMonitor, replicas: -1}\nservices:",
                1,
            )
        )
        for command in ("validate", "run"):
            result = run_cli(command, "-f", str(broken), *EXAMPLE_AGENTS)
            assert result.returncode == 1
            assert result.stdout == ""
            assert str(broken) in result.stderr
            assert "deployments.second.replicas" in result.stderr


@pytest.mark.parametrize("port", ["0", "65536", "x"])
def test_command_port_out_of_range_is_a_usage_error(port):
    result = run_cli(
        *("run", "-f", str(EXAMPLE), *EXAMPLE_AGENTS),
        *("--command-port", port),
    )

    assert result.returncode == 2
    assert "--command-port" in result.stderr


def test_agents_are_loaded_from_app_dir(tmp_path):
    folder = agents_dir(tmp_path)
    args = ("-f", str(folder / "app.yaml"), "--agents", "manifest_agents")

    assert run_cli("validate", *args, cwd=folder).returncode == 0
    elsewhere = run_cli("validate", *args, cwd=tmp_path)
    assert elsewhere.returncode == 1
    assert "manifest_agents" in elsewhere.stderr
    assert run_cli("validate", *args, "--app-dir", "app", cwd=tmp_path).returncode == 0

    port = free_port()
    with running(
        *args, "--app-dir", "app", "--command-port", str(port), cwd=tmp_path
    ) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", 1)
        process.send_signal(signal.SIGINT)
        assert process.wait(20) == 0


def test_example_manifest_starts_gateway_and_shuts_down(tmp_path):
    port = free_port()
    example = str(example_copy(tmp_path, 0))
    with running(
        *("-f", example, *EXAMPLE_AGENTS),
        *("--command-port", str(port)),
    ) as process:
        line = first_line(process)
        prefix = "Manifest started (gateway: http://127.0.0.1:"
        assert line.startswith(prefix)
        gateway_port = int(line.removeprefix(prefix).removesuffix(")"))
        wait_ready(port, "system-disk", 1)
        wait_ready(port, "temp-disk", 1)

        status = run_cli(
            *("workload-status", "system-disk", "--format", "json"),
            *("--socket", f"tcp://127.0.0.1:{port}"),
        )
        assert json.loads(status.stdout)["desired_replicas"] == 1
        # The file names another port, which --command-port replaced.
        again = run_cli("apply", "-f", example, "--socket", f"tcp://127.0.0.1:{port}")
        assert again.stdout == "No changes (generation 1)\n", again.stderr

        for route, path in (("system", "/"), ("temp", "/tmp")):
            call = urllib.request.Request(
                f"http://127.0.0.1:{gateway_port}/disk/{route}",
                json.dumps({"capability": "status", "arguments": {}}).encode(),
                {"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(call, timeout=10) as response:
                reading = json.load(response)["result"]
            # The path is set in each Deployment, the threshold in the ConfigMap.
            assert reading["path"] == path and reading["low"] is True

        process.send_signal(signal.SIGTERM)
        assert process.wait(20) == 0
    assert_bindable(port)
    assert_bindable(gateway_port)


def test_gateway_bind_failure_releases_command_socket(tmp_path):
    port = free_port()
    with listener() as busy:
        result = run_cli(
            *("run", "-f", str(example_copy(tmp_path, busy))),
            *(*EXAMPLE_AGENTS, "--command-port", str(port)),
        )

    assert result.returncode == 1
    assert "Manifest started" not in result.stdout
    assert "Error:" in result.stderr
    assert "Traceback" not in result.stderr
    assert_bindable(port)


def test_forked_agent_that_ignores_the_stop_is_still_terminated(tmp_path):
    folder = agents_dir(tmp_path)
    port = free_port()
    with running(
        *("-f", "app.yaml", "--agents", "forked_agents"),
        *("--command-port", str(port)),
        cwd=folder,
    ) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", 1)
        process.send_signal(signal.SIGTERM)
        # Past the 10 s cooperative wait, the engine sends SIGTERM to the agent.
        assert process.wait(30) == 0


@pytest.mark.parametrize("method", ["spawn", "fork"])
def test_ctrl_c_in_a_terminal_lets_process_agents_stop(tmp_path, monkeypatch, method):
    if method not in multiprocessing.get_all_start_methods():
        pytest.skip(f"{method} is not available")
    monkeypatch.setenv("START_METHOD", method)
    folder = agents_dir(tmp_path)
    port = free_port()
    with running(
        *("-f", "app.yaml", "--agents", "cooperative_agents"),
        *("--command-port", str(port)),
        cwd=folder,
    ) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", 1)
        time.sleep(1)  # Let the agent reach the wait on its stop event.
        # A terminal signals the whole foreground group, agents included.
        os.killpg(process.pid, signal.SIGINT)
        assert process.wait(20) == 0
    assert (folder / "stopped").exists()
    # on_stop() runs in the engine: only this tells that the agent was not killed.
    assert (folder / "finished").exists()


def test_surviving_agent_makes_run_exit_with_an_error(tmp_path):
    folder = agents_dir(tmp_path)
    port = free_port()
    with running(
        *("-f", "app.yaml", "--agents", "stuck_agents"),
        *("--command-port", str(port)),
        cwd=folder,
    ) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", 1)
        process.send_signal(signal.SIGTERM)
        assert process.wait(25) == 1


def test_manifest_decides_which_commands_are_allowed(tmp_path):
    folder = agents_dir(tmp_path)
    port, other = free_port(), free_port()
    manifest = folder / "app.yaml"
    manifest.write_text(
        WORKER + f"orchestrator: {{commands: {{port: {port}, allow: development}}}}\n"
    )
    args = ("-f", "app.yaml", "--agents", "manifest_agents")
    with running(*args, cwd=folder) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", 1)
        socket_args = ("--socket", f"tcp://127.0.0.1:{port}")
        run_cli("scale", "workers", "2", *socket_args)
        wait_ready(port, "workers", 2)
        # A remote shutdown ends the foreground process too.
        run_cli("shutdown", *socket_args)
        assert process.wait(20) == 0

    manifest.write_text(WORKER + f"orchestrator: {{commands: {{port: {port}}}}}\n")
    with running(*args, "--command-port", str(other), cwd=folder) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(other, "workers", 1)
        assert_bindable(port)
        denied = run_cli(
            "scale", "workers", "2", "--socket", f"tcp://127.0.0.1:{other}"
        )
        assert "not allowed" in denied.stdout
