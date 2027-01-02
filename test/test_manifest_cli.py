"""`pyorchestrate validate` and `run`, as real processes on real ports."""

from collections.abc import Iterator
from contextlib import contextmanager
import json
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import psutil
import pytest

from PyOrchestrate.client import request
from PyOrchestrate.manifest.commands import load_agents
from PyOrchestrate.manifest.yaml_loader import ManifestError
from test.processes import (
    WINDOWS,
    ask_to_end,
    end_group,
    family,
    interrupt,
    interrupt_group,
    interruptible,
    kill_all,
)
from test.submitting import TEMPORARY, free_port
from test.test_workload_lifecycle import wait_for

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "projects" / "disk_monitor" / "orchestrator.yaml"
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
from PyOrchestrate import Orchestrator
from PyOrchestrate.core.agent import BaseProcessAgent

Orchestrator.Config.agent_stop_timeout = 2.0  # No manifest can: it would be 10.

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
        Path("waiting").touch()
        self.control_events.stop_event.wait()
        Path("finished").touch()

    def on_stop(self):
        super().on_stop()
        Path("stopped").touch()
"""

STUCK_MODULE = """
import time
from PyOrchestrate import Orchestrator
from PyOrchestrate.core.agent import BaseThreadAgent

Orchestrator.Config.agent_stop_timeout = 2.0  # No manifest can: it would be 10.


class Worker(BaseThreadAgent):
    def execute(self):
        super().execute()
        while True:
            time.sleep(1)
"""


JOBS_MODULE = """
from PyOrchestrate.core.agent import BaseThreadAgent


class Report(BaseThreadAgent):
    def execute(self):
        super().execute()


class Computed(Report):
    class Config(BaseThreadAgent.Config):
        host: str = "a"
        address: str = ""

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.host = kwargs.get("host", "a")
            self.address = f"https://{self.host}"
"""

JOBS = """
version: 1
jobs:
  now: {agent: Report}
  later: {agent: Report, start: manual, maxAttempts: 2}
  other: {agent: Report, start: manual}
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
def running(
    *args: str, cwd: Path = ROOT, errors: Path = Path(os.devnull)
) -> Iterator[subprocess.Popen[str]]:
    """Start the CLI, with stderr in ``errors``, and leave no process behind."""
    with errors.open("w") as stderr:
        process = subprocess.Popen(
            cli("run", *args),
            cwd=cwd,
            env=environment(),
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            start_new_session=True,
            **interruptible(),
        )
    left: list[psutil.Process] = []
    try:
        yield process
    finally:
        if process.poll() is None:
            left = family(process)
            ask_to_end(process)
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        end_group(process)  # agents left by a failure
        kill_all(left)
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


def assert_bindable(port: int) -> None:
    with socket.socket() as sock:
        # Connections just closed may linger in TIME_WAIT; a listener may not.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen()


def ask(port: int, command: str, *args: str) -> dict:
    answer = request(
        f"tcp://127.0.0.1:{port}", command, list(args), sender="test", timeout=5
    )
    return answer.get("data") or {}


def wait_status(port: int, workload: str, **expected: object) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        data = ask(port, "workload_status", workload)
        if expected.items() <= data.items():
            return data
        time.sleep(0.1)
    raise AssertionError(f"{workload} did not reach {expected}")


def wait_ready(port: int, workload: str, count: int) -> dict:
    return wait_status(port, workload, ready=count)


def example_copy(tmp_path: Path, gateway_port: int) -> Path:
    text = EXAMPLE.read_text()
    assert "port: 8001" in text and "min_free_percent: 10.0" in text
    text = text.replace("port: 8001", f"port: {gateway_port}")
    text = text.replace("path: /tmp", f"path: {json.dumps(TEMPORARY)}")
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
    (folder / "jobs_agents.py").write_text(JOBS_MODULE)
    (folder / "jobs.yaml").write_text(JOBS)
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


def agents_package(tmp_path: Path, init: str | None, **modules: str) -> Path:
    """Write the package ``pkg_agents`` and return the directory it is in."""
    package = tmp_path / "pkg_agents"
    package.mkdir()
    if init is not None:
        (package / "__init__.py").write_text(init)
    for name, source in modules.items():
        (package / f"{name}.py").write_text(source)
    return tmp_path


def test_package_exposes_the_agents_of_its_submodules(tmp_path, clean_imports):
    folder = agents_package(
        tmp_path,
        "from outside import Outsider\nfrom pkg_agents.work import Worker\n",
        work=AGENTS_MODULE,
    )
    (folder / "outside.py").write_text(
        "from PyOrchestrate.core.agent import BaseThreadAgent\n"
        "class Outsider(BaseThreadAgent):\n"
        "    def execute(self): super().execute()\n"
    )

    assert list(load_agents("pkg_agents", app_dir=folder)) == ["Worker"]


@pytest.mark.parametrize("init", ["", None])
def test_empty_package_says_where_to_import_the_agents(tmp_path, clean_imports, init):
    folder = agents_package(tmp_path, init, work=AGENTS_MODULE)

    with pytest.raises(ManifestError, match="import them in") as refused:
        load_agents("pkg_agents", app_dir=folder)
    # The whole path: an installed package may have the same name.
    init_file = folder.resolve() / "pkg_agents" / "__init__.py"
    assert str(init_file) in str(refused.value)


def test_two_agents_with_one_name_are_refused(tmp_path, clean_imports):
    init = (
        "from pkg_agents.one import Worker\n"
        "from pkg_agents.two import Worker as Other\n"
    )
    folder = agents_package(tmp_path, init, one=AGENTS_MODULE, two=AGENTS_MODULE)

    with pytest.raises(ManifestError, match="Worker.*pkg_agents.one.*pkg_agents.two"):
        load_agents("pkg_agents", app_dir=folder)


def test_package_can_replace_an_agent_of_its_submodules(tmp_path, clean_imports):
    init = "from pkg_agents.work import Worker as Old\nclass Worker(Old): ...\n"
    folder = agents_package(tmp_path, init, work=AGENTS_MODULE)

    agents = load_agents("pkg_agents", app_dir=folder)

    assert agents["Worker"].__module__ == "pkg_agents"


def test_two_classes_with_one_name_in_a_module_are_accepted(tmp_path, clean_imports):
    made = "\ndef make():\n    class Made(Worker): ...\n    return Made\n"
    (tmp_path / "made_agents.py").write_text(
        AGENTS_MODULE + made + "First = make()\nLast = make()\n"
    )

    agents = load_agents("made_agents", app_dir=tmp_path)

    assert agents["Made"] is sys.modules["made_agents"].Last


def test_run_starts_a_process_agent_of_a_package(tmp_path):
    agents_package(tmp_path, "from pkg_agents.work import Worker\n", work=AGENTS_MODULE)
    (tmp_path / "app.yaml").write_text(WORKER)
    port = free_port()

    with running(
        *("-f", "app.yaml", "--agents", "pkg_agents"),
        *("--command-port", str(port)),
        cwd=tmp_path,
    ) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", 1)
        interrupt(process)
        assert process.wait(20) == 0


def test_validate_finds_the_default_files(tmp_path):
    (tmp_path / "agents.py").write_text(AGENTS_MODULE)
    (tmp_path / "orchestrator.yaml").write_text(WORKER)

    result = run_cli("validate", cwd=tmp_path)

    assert (result.returncode, result.stdout) == (0, "Manifest valid\n")


@pytest.mark.parametrize("command", ["validate", "run", "apply"])
def test_missing_default_manifest_suggests_the_option(tmp_path, command):
    result = run_cli(command, cwd=tmp_path)

    assert result.returncode == 1
    assert "orchestrator.yaml: not found in this directory" in result.stderr
    assert "pass -f" in result.stderr
    assert "pyorchestrate create" in result.stderr


def test_missing_default_agents_suggests_the_option(tmp_path):
    (tmp_path / "orchestrator.yaml").write_text(WORKER)

    result = run_cli("validate", cwd=tmp_path)

    assert result.returncode == 1
    assert f"no module 'agents' in {tmp_path.resolve()}" in result.stderr
    assert "pass --agents" in result.stderr


def test_agents_that_miss_a_library_name_the_library(tmp_path):
    (tmp_path / "orchestrator.yaml").write_text(WORKER)
    (tmp_path / "agents.py").write_text("import absent_library\n")

    result = run_cli("validate", cwd=tmp_path)

    assert result.returncode == 1
    assert "absent_library" in result.stderr
    assert "pass --agents" not in result.stderr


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
        interrupt(process)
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

        for route, path in (("system", "/"), ("temp", TEMPORARY)):
            call = urllib.request.Request(
                f"http://127.0.0.1:{gateway_port}/disk/{route}",
                json.dumps({"capability": "status", "arguments": {}}).encode(),
                {"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(call, timeout=10) as response:
                reading = json.load(response)["result"]
            # The path is set in each Deployment, the threshold in the ConfigMap.
            assert reading["path"] == path and reading["low"] is True

        ask_to_end(process)
        assert process.wait(20) == 0
    assert_bindable(port)
    assert_bindable(gateway_port)


def test_gateway_listens_on_the_host_of_the_option(tmp_path):
    port = free_port()
    with running(
        *("-f", str(example_copy(tmp_path, 0)), *EXAMPLE_AGENTS),
        *("--command-port", str(port), "--gateway-host", "0.0.0.0"),
    ) as process:
        line = first_line(process)
        prefix = "Manifest started (gateway: http://0.0.0.0:"
        assert line.startswith(prefix)
        gateway_port = int(line.removeprefix(prefix).removesuffix(")"))
        wait_ready(port, "system-disk", 1)
        route = f"http://127.0.0.1:{gateway_port}/disk/system"
        with urllib.request.urlopen(route, timeout=10) as response:
            assert response.status == 200
        interrupt(process)
        assert process.wait(20) == 0


def test_gateway_host_without_a_gateway_changes_nothing(tmp_path):
    folder, port, errors = agents_dir(tmp_path), free_port(), tmp_path / "errors"
    with running(
        *("-f", "app.yaml", "--agents", "manifest_agents"),
        *("--command-port", str(port), "--gateway-host", "0.0.0.0"),
        cwd=folder,
        errors=errors,
    ) as process:
        assert first_line(process) == "Manifest started"
        # On Windows Ctrl+C reaches the agent too, and it may still be starting.
        wait_ready(port, "workers", 1)
        # Before the Ctrl+C: there the agent ends with a traceback, whose paths have
        # the name of this test.
        assert "gateway" not in errors.read_text().lower()
        interrupt(process)
        assert process.wait(20) == 0, errors.read_text()


@pytest.mark.parametrize("host", ["", " 0.0.0.0"])
def test_empty_gateway_host_is_a_usage_error(host):
    result = run_cli(
        *("run", "-f", str(EXAMPLE), *EXAMPLE_AGENTS),
        *("--gateway-host", host),
    )

    assert result.returncode == 2
    assert "Argument --gateway-host: " in result.stderr


def test_the_host_of_the_gateway_does_not_stop_apply(tmp_path):
    port, example = free_port(), str(example_copy(tmp_path, 0))
    with running(
        *("-f", example, *EXAMPLE_AGENTS),
        *("--command-port", str(port), "--gateway-host", "0.0.0.0"),
    ) as process:
        assert first_line(process).startswith("Manifest started")
        described = ask(port, "get_manifest")
        result = run_cli("apply", "-f", example, "--socket", f"tcp://127.0.0.1:{port}")
    # Told as something a manifest cannot say, and not as a change.
    assert {"path": ["gateway", "host"], "text": None} in described["code_only"]
    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout == "No changes (generation 1)\n"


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
        ask_to_end(process)
        # Past the cooperative wait, the engine sends SIGTERM to the agent.
        assert process.wait(30) == 0


@pytest.mark.xfail(
    WINDOWS,
    reason="on Windows Ctrl+C interrupts the process agents too, as the docs say",
    raises=AssertionError,
    strict=True,
)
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
        # The agent has reached the wait on its stop event.
        wait_for((folder / "waiting").exists, timeout=30)
        # A terminal signals the whole foreground group, agents included.
        interrupt_group(process)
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
        ask_to_end(process)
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


JOBS_ARGS = ("-f", "jobs.yaml", "--agents", "jobs_agents")


def test_validate_accepts_a_file_of_jobs_only(tmp_path):
    result = run_cli("validate", *JOBS_ARGS, cwd=agents_dir(tmp_path))
    assert (result.returncode, result.stdout) == (0, "Manifest valid\n")
    assert result.stderr == ""


def test_run_of_jobs_only_runs_them_and_stays_up(tmp_path):
    folder, port = agents_dir(tmp_path), free_port()
    (folder / "jobs.yaml").write_text(
        JOBS + f"orchestrator: {{commands: {{port: {port}, allow: development}}}}\n"
    )
    with running(*JOBS_ARGS, cwd=folder, errors=tmp_path / "errors") as process:
        assert first_line(process) == "Manifest started"
        wait_status(port, "now", result="succeeded", runs_started=1)
        wait_status(port, "later", start="manual", runs_started=0, result=None)
        described = ask(port, "get_manifest")
        assert described["generation"] == 1
        assert list(described["document"]["jobs"]) == ["now", "later", "other"]
        run_cli("run-job", "later", "--socket", f"tcp://127.0.0.1:{port}")
        wait_status(port, "later", result="succeeded", runs_started=1)
        time.sleep(0.5)
        assert process.poll() is None
        ask_to_end(process)
        assert process.wait(20) == 0
    assert "Warning: " not in (tmp_path / "errors").read_text()


def test_a_manifest_allows_the_commands_by_client(tmp_path):
    folder, port = agents_dir(tmp_path), free_port()
    (folder / "app.yaml").write_text(
        WORKER + "orchestrator:\n"
        f"  commands: {{port: {port}, allow: {{console: development}}}}\n"
    )
    args = ("-f", "app.yaml", "--agents", "manifest_agents")
    with running(*args, cwd=folder) as process:
        assert first_line(process) == "Manifest started"
        codes = [
            request(
                *(f"tcp://127.0.0.1:{port}", "scale_workload", ["workers", 1]),
                sender=sender,
                timeout=5,
            )["code"]
            for sender in ("cli", "mcp_server", "web_interface")
        ]
    assert codes == [403, 403, 0]


@pytest.mark.parametrize(
    ("allow", "with_port", "why"),
    [
        (None, False, "the command interface is off"),
        # The option opens the interface with the default preset.
        (None, True, "the commands allowed (production) do not include run_job"),
        (
            "production",
            False,
            "the commands allowed (production) do not include run_job",
        ),
        (
            "{cli: monitoring, mcp: production}",
            False,
            "the commands allowed (cli: monitoring, mcp: production) do not include "
            "run_job",
        ),
        ("{cli: monitoring, console: development}", False, None),
    ],
)
def test_run_warns_of_the_jobs_nobody_can_run(tmp_path, allow, with_port, why):
    folder, port, errors = agents_dir(tmp_path), free_port(), tmp_path / "errors"
    if allow:
        (folder / "jobs.yaml").write_text(
            JOBS + f"orchestrator: {{commands: {{port: {port}, allow: {allow}}}}}\n"
        )
    options = ("--command-port", str(port)) if with_port else ()
    with running(*JOBS_ARGS, *options, cwd=folder, errors=errors) as process:
        assert first_line(process) == "Manifest started"
        ask_to_end(process)
        assert process.wait(20) == 0
    lines = [ln for ln in errors.read_text().splitlines() if "Warning: " in ln]
    warning = f"Warning: {why}, so nobody can run these Jobs: later, other"
    assert lines == ([warning] if why else [])


def test_the_file_of_run_changes_nothing_when_applied(tmp_path):
    folder, port = agents_dir(tmp_path), free_port()
    # Taken apart, this Config would not give back the value of the file.
    job = "  computed: {agent: Computed, config: {host: b}, start: manual}\n"
    (folder / "jobs.yaml").write_text(
        JOBS
        + job
        + f"orchestrator: {{commands: {{port: {port}, allow: development}}}}\n"
    )
    with running(*JOBS_ARGS, cwd=folder) as process:
        assert first_line(process) == "Manifest started"
        address = f"tcp://127.0.0.1:{port}"
        result = run_cli(
            # Also without a Deployment to wait for.
            *("apply", "-f", "jobs.yaml", "--wait", "5", "--socket", address),
            cwd=folder,
        )
    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout == "No changes (generation 1)\n"


def test_run_gives_the_orchestrator_the_logger_of_the_manifest(tmp_path):
    folder, port = agents_dir(tmp_path), free_port()
    (folder / "app.yaml").write_text(
        WORKER
        + "orchestrator:\n"
        + f"  commands: {{port: {port}, allow: development}}\n"
        + "  logger: {level: WARNING, filename: main}\n"
        + "  logs: {collectLevel: ERROR}\n"
    )
    args = ("-f", "app.yaml", "--agents", "manifest_agents")
    with running(*args, cwd=folder) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", 1)
        assert ask(port, "logs")["level"] == "ERROR"
        run_cli("shutdown", "--socket", f"tcp://127.0.0.1:{port}")
        assert process.wait(20) == 0
    written = (folder / "logs" / "main.log").read_text()
    assert "INFO" not in written and "DEBUG" not in written
