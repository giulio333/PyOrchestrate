"""`pyorchestrate apply` against `run`, as real processes on real ports."""

from collections.abc import Iterator
from contextlib import contextmanager
import json
from pathlib import Path
import signal
import subprocess
import time
import urllib.request

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.client import request
from test.submitting import free_port
from test.test_manifest_cli import (
    EXAMPLE_AGENTS,
    ROOT,
    WORKER,
    example_copy,
    first_line,
    run_cli,
    running,
    wait_ready,
)
from test.test_rollout import Server

pytestmark = pytest.mark.slow

AGENTS = """
import time
from PyOrchestrate.core.agent import BaseProcessAgent


class Worker(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        label: str = "one"
        broken: bool = False
        crash_after: float = 0.0

    config: Config

    def setup(self):
        super().setup()
        if self.config.broken:
            raise RuntimeError("cannot start")

    def execute(self):
        super().execute()
        if self.config.crash_after:
            time.sleep(self.config.crash_after)
            raise RuntimeError("cannot run")
        self.control_events.stop_event.wait()

    def on_stop(self):
        super().on_stop()
        time.sleep(0.3)
"""


class Running:
    """A `run` process and the `apply` that talks to it."""

    def __init__(self, folder: Path, port: int, process: subprocess.Popen[str]):
        self.folder, self.port, self.process = folder, port, process

    def write(self, replicas: int = 1, *extra: str, **config: object) -> None:
        text = WORKER.replace("replicas: 1", f"replicas: {replicas}")
        if config:
            text = text.replace("}", f", config: {json.dumps(config)}}}")
        (self.folder / "app.yaml").write_text("\n".join([text, self.commands, *extra]))

    @property
    def commands(self) -> str:
        return f"orchestrator: {{commands: {{port: {self.port}, allow: development}}}}"

    def apply(self, *args: str) -> subprocess.CompletedProcess[str]:
        address = f"tcp://127.0.0.1:{self.port}"
        return run_cli(
            *("apply", "-f", "app.yaml", "--socket", address, *args), cwd=self.folder
        )

    def status(self) -> dict:
        return wait_ready(self.port, "workers", 1)


@contextmanager
def started(folder: Path, replicas: int = 1) -> Iterator[Running]:
    port = free_port()
    (folder / "apply_agents.py").write_text(AGENTS)
    app = Running(folder, port, None)  # type: ignore[arg-type]
    app.write(replicas)
    with running("-f", "app.yaml", "--agents", "apply_agents", cwd=folder) as process:
        app.process = process
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", replicas)
        yield app


def test_run_and_apply_use_the_default_files(tmp_path):
    port = free_port()
    commands = f"orchestrator: {{commands: {{port: {port}, allow: development}}}}\n"
    manifest = tmp_path / "orchestrator.yaml"
    manifest.write_text(WORKER + commands)
    (tmp_path / "agents.py").write_text(AGENTS)

    with running(cwd=tmp_path) as process:
        assert first_line(process) == "Manifest started"
        wait_ready(port, "workers", 1)
        manifest.write_text(WORKER.replace("replicas: 1", "replicas: 2") + commands)
        result = run_cli("apply", "--socket", f"tcp://127.0.0.1:{port}", cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        wait_ready(port, "workers", 2)
        process.send_signal(signal.SIGINT)
        assert process.wait(20) == 0


def reading(gateway_port: int) -> dict:
    call = urllib.request.Request(
        f"http://127.0.0.1:{gateway_port}/disk/system",
        json.dumps({"capability": "status", "arguments": {}}).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(call, timeout=10) as response:
        return json.load(response)["result"]


def test_apply_updates_a_running_manifest(tmp_path):
    port = free_port()
    path = example_copy(tmp_path, 0)
    text = path.read_text().replace("port: 5555", f"port: {port}")
    path.write_text(text)
    with running("-f", str(path), *EXAMPLE_AGENTS) as process:
        gateway_port = int(first_line(process).rstrip(")").rpartition(":")[2])
        wait_ready(port, "system-disk", 1)
        assert reading(gateway_port)["low"] is True

        path.write_text(
            text.replace("min_free_percent: 100.0", "min_free_percent: 0.0")
        )
        result = run_cli(
            *("apply", "-f", str(path), "--wait", "30"),
            *("--socket", f"tcp://127.0.0.1:{port}"),
        )
        assert (result.returncode, result.stderr) == (0, "")
        assert result.stdout.splitlines() == [
            "configMap   disk-defaults  update",
            "deployment  system-disk    rollout  config changed",
            "deployment  temp-disk      rollout  config changed",
            "Manifest applied (generation 2)",
            "Every Deployment is ready",
        ]
        assert reading(gateway_port)["low"] is False
        assert process.poll() is None


def test_dry_run_prints_changes_only(tmp_path):
    with started(tmp_path) as app:
        app.write(2)
        result = app.apply("--dry-run", "--wait", "30")
        assert result.returncode == 0
        assert result.stdout.splitlines() == [
            "deployment  workers  update  replicas 1 -> 2",
            "Dry run: nothing was applied (generation 1)",
        ]
        assert app.status()["desired_replicas"] == 1
        data = json.loads(app.apply("--format", "json").stdout)
        assert (data["generation"], data["dry_run"]) == (2, False)
        assert data["changes"][0]["detail"] == "replicas 1 -> 2"
        result = app.apply("--if-generation", "1")
        assert result.returncode == 1
        assert "the generation is 2, not 1" in result.stderr
        assert app.apply().stdout == "No changes (generation 2)\n"


def test_removal_without_prune_exits_1(tmp_path):
    with started(tmp_path) as app:
        app.write(1, "configMaps: {extra: {key: 1}}")
        assert app.apply().returncode == 0
        app.write(1)
        result = app.apply()
        assert (result.returncode, result.stdout) == (1, "")
        assert "prune: configMap extra" in result.stderr
        assert app.apply("--prune").returncode == 0


def test_wait_timeout_exits_1(tmp_path):
    with started(tmp_path) as app:
        app.write(1, broken=True)
        result = app.apply("--wait", "2")
        assert result.returncode == 1
        assert "Manifest applied (generation 2)" in result.stdout
        assert "not ready after 2 s: workers (0/1 ready)" in result.stderr
        # Nothing is undone; the previous file brings the replica back.
        app.write(1)
        assert app.apply("--wait", "30").returncode == 0


def test_wait_tells_what_a_deployment_waits_for(tmp_path):
    with started(tmp_path) as app:
        app.write(1, "jobs: {seed: {agent: Worker, start: manual}}")
        text = (tmp_path / "app.yaml").read_text()
        late = "  late: {agent: Worker, replicas: 1, dependsOn: [seed]}"
        text = text.replace("deployments:", f"deployments:\n{late}")
        (tmp_path / "app.yaml").write_text(text)
        result = app.apply("--wait", "1")
        assert result.returncode == 1
        assert "late (0/1 ready, seed has not been run)" in result.stderr


def test_wait_does_not_accept_a_replica_that_crashes_once_started(tmp_path):
    with started(tmp_path) as app:
        app.write(1, crash_after=1.5)
        result = app.apply("--wait", "8")
        assert result.returncode == 1
        assert "ready" not in result.stdout
        assert "not ready after 8 s: workers (0/1 ready)" in result.stderr


def test_wait_accepts_a_deployment_scaled_to_zero(tmp_path):
    with started(tmp_path) as app:
        app.write(0)
        assert app.apply("--wait", "30").returncode == 0


def test_apply_without_permission_or_known_agents_exits_1(tmp_path):
    manifest = tmp_path / "app.yaml"
    manifest.write_text(WORKER)
    port = free_port()
    for allowed, reason in (
        ("production", "'apply_manifest' is not allowed"),
        (None, "unknown agent 'Worker' (known: Server)"),
    ):
        orchestrator = Orchestrator(
            Orchestrator.Config(
                command_zmq_address=f"tcp://127.0.0.1:{port}", allowed_commands=allowed
            )
        )
        try:
            orchestrator.start()
            orchestrator.apply(DeploymentSpec("workers", AgentTemplate(Server), 1))
            result = run_cli(
                *("apply", "-f", str(manifest), "--socket", f"tcp://127.0.0.1:{port}")
            )
        finally:
            orchestrator.shutdown()
        assert (result.returncode, result.stdout) == (1, "")
        assert reason in result.stderr


def test_apply_prunes_an_orchestrator_started_from_code(tmp_path):
    manifest = tmp_path / "app.yaml"
    manifest.write_text(WORKER.replace("Worker", "Server").replace("workers", "other"))
    address = f"tcp://127.0.0.1:{free_port()}"
    orchestrator = Orchestrator(Orchestrator.Config(command_zmq_address=address))
    try:
        orchestrator.start()
        orchestrator.apply(DeploymentSpec("workers", AgentTemplate(Server), 1))
        orchestrator.apply(JobSpec("job", AgentTemplate(Server)))
        command = ("apply", "-f", str(manifest), "--socket", address)
        result = run_cli(*command)
        assert result.returncode == 1
        assert "requires prune: deployment workers" in result.stderr
        assert run_cli(*command, "--prune").returncode == 0
        assert set(orchestrator.resources().deployments) == {"other"}
        job = orchestrator.workload("job")
        assert (job.stopping, job.result) == (0, None)
    finally:
        orchestrator.shutdown()


def test_unusable_file_or_address_exits_1(tmp_path):
    result = run_cli("apply", "-f", str(tmp_path / "missing.yaml"))
    assert result.returncode == 1 and "missing.yaml" in result.stderr
    manifest = tmp_path / "app.yaml"
    manifest.write_text(WORKER)
    address = f"tcp://127.0.0.1:{free_port()}"
    result = run_cli("apply", "-f", str(manifest), "--socket", address)
    assert result.returncode == 1
    assert f"No orchestrator answers at {address} (from --socket)" in result.stderr


def test_the_port_is_the_one_of_the_file_applied(tmp_path):
    manifest = tmp_path / "app.yaml"
    port = free_port()
    commands = f"orchestrator: {{commands: {{port: {port}}}}}\n"
    manifest.write_text(f"version: 1\n{commands}")

    result = run_cli("apply", "-f", str(manifest))

    assert result.returncode == 1
    assert f"No orchestrator answers at tcp://127.0.0.1:{port}" in result.stderr


@pytest.mark.parametrize("option", ["--wait=0", "--wait=nan", "--if-generation=0"])
def test_out_of_range_options_are_usage_errors(option):
    assert run_cli("apply", "-f", "app.yaml", option).returncode == 2


def test_sigterm_during_a_rollout_exits_cleanly(tmp_path):
    with started(tmp_path, replicas=3) as app:
        pids = agent_pids(app.port)
        app.write(3, label="two")
        assert app.apply().returncode == 0
        pids |= agent_pids(app.port)
        status = request(
            f"tcp://127.0.0.1:{app.port}",
            "workload_status",
            ["workers"],
            sender="test",
            timeout=5,
        )["data"]
        assert len(status["instance_revisions"]) == 2  # still rolling
        app.process.send_signal(signal.SIGTERM)
        assert app.process.wait(20) == 0
        deadline = time.monotonic() + 5
        while alive(pids) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert alive(pids) == set()


def agent_pids(port: int) -> set[int]:
    answer = request(f"tcp://127.0.0.1:{port}", "stats", sender="test", timeout=5)
    agents = answer["data"]["agents"]
    return {agent["pid"] for agent in agents if isinstance(agent.get("pid"), int)}


def alive(pids: set[int]) -> set[int]:
    listed = subprocess.run(
        ["ps", "-o", "pid=", "-p", ",".join(map(str, pids))],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    return {int(line) for line in listed.stdout.split()}
