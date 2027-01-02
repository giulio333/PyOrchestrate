"""The official image, with real projects in it: what a user does, done with Docker.

It tests the image named by ``PYORCHESTRATE_IMAGE``, and is skipped without one:

    docker build --tag pyorchestrate:tested .
    PYORCHESTRATE_IMAGE=pyorchestrate:tested uv run pytest test/test_docker_image.py
"""

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
from textwrap import dedent
import time
import urllib.error
import urllib.request
from uuid import uuid4

import pytest

from test.test_manifest_cli import ROOT, run_cli

IMAGE = os.environ.get("PYORCHESTRATE_IMAGE", "")
OFFICIAL = "ghcr.io/giulio333/pyorchestrate"
PAGE = ROOT / "docs" / "learn" / "introduction" / "docker.mdx"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not IMAGE, reason="PYORCHESTRATE_IMAGE names no image"),
]

WORKS = "closing-agent-works"
CLOSED = "closing-agent-closed"

# When the first process of a container ends, the others are killed: only this line
# tells that a process agent had the time to close.
CLOSING = f"""
from PyOrchestrate.agent import LoopingProcessAgent


class Closing(LoopingProcessAgent):
    class Config(LoopingProcessAgent.Config):
        min_interval: float = 0.2

    config: Config

    def cycle(self) -> None:
        self.logger.info("{WORKS}")

    def on_close(self) -> None:
        self.logger.info("{CLOSED}")
"""


def docker(
    *args: str, check: bool = True, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``docker``, with what it writes on stderr in ``stdout`` too."""
    result = subprocess.run(
        ["docker", *args],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=120,
    )
    assert not check or result.returncode == 0, f"docker {args}: {result.stdout}"
    return result


def unique() -> str:
    return f"pyorchestrate-test-{uuid4().hex[:12]}"


def as_user() -> tuple[str, str]:
    return ("--user", f"{os.getuid()}:{os.getgid()}")


def mounted(directory: Path) -> tuple[str, str]:
    return ("--volume", f"{directory}:/app")


@contextmanager
def container(image: str, *options: str) -> Iterator[str]:
    """Run a container under a name of its own, and leave nothing of it behind."""
    name = unique()
    try:
        docker("run", "--detach", "--name", name, *options, image)
        yield name
    except BaseException:
        # In the CI this is all there is to understand a failure.
        print(docker("ps", "--all", "--filter", f"name={name}", check=False).stdout)
        print(docker("logs", name, check=False).stdout)
        raise
    finally:
        docker("rm", "--force", "--volumes", name, check=False)


def blocks(title: str) -> list[str]:
    """Return the code blocks of the page with this language and title.

    So what the page tells to copy is what is tried, but for the name of the image.
    """
    fence = re.compile(rf"^ *```{re.escape(title)}\n(.*?)^ *```$", re.S | re.M)
    found = fence.findall(PAGE.read_text(encoding="utf-8"))
    return [dedent(code).replace(OFFICIAL, IMAGE) for code in found]


def block(title: str) -> str:
    (content,) = blocks(title)
    return content


@contextmanager
def built(project: Path, dockerfile: str | None = None) -> Iterator[str]:
    """Build a project with the files of the page, or with another ``Dockerfile``."""
    dockerfile = dockerfile or block("dockerfile Dockerfile")
    (project / "Dockerfile").write_text(dockerfile)
    (project / ".dockerignore").write_text(block("text .dockerignore"))
    name = unique()
    try:
        docker("build", "--tag", name, str(project))
        yield name
    finally:
        docker("rmi", "--force", name, check=False)


def until(condition: Callable[[], bool], what: str, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"{what}: not within {timeout:g} s"
        time.sleep(0.2)


def wait_for_line(name: str, text: str) -> None:
    until(lambda: text in docker("logs", name).stdout, f"{text!r} in the logs")


def published(name: str, port: int) -> str:
    """Return ``127.0.0.1:PORT`` for a port published on one Docker has chosen."""
    return docker("port", name, str(port)).stdout.split()[0]


def answer_of(call: str | urllib.request.Request, timeout: float = 60) -> dict:
    """Ask until the answer is 200.

    Docker accepts the connections before the program listens, and a gateway refuses
    the calls until a replica is ready.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            with urllib.request.urlopen(call, timeout=10) as response:
                return json.load(response)
        except OSError as error:  # Also an answer other than 200.
            assert time.monotonic() < deadline, f"no answer: {error}"
            time.sleep(0.2)


def greeting(address: str) -> dict:
    """Call the capability that ``create --gateway`` writes."""
    return answer_of(
        urllib.request.Request(
            f"http://{address}/hello",
            json.dumps({"capability": "greet", "arguments": {}}).encode(),
            {"Content-Type": "application/json"},
        )
    )


def assert_stops_cleanly(name: str) -> None:
    started = time.monotonic()
    docker("stop", name)
    took = time.monotonic() - started
    status = docker("inspect", "--format", "{{.State.ExitCode}}", name).stdout.strip()
    # Docker kills after ten seconds.
    assert (status, took < 8) == ("0", True), f"exit code {status} after {took:.1f} s"
    assert CLOSED in docker("logs", name).stdout


def create(directory: Path, *options: str) -> Path:
    """Create a project with the image, and add to it an agent that says it closes."""
    docker(
        *("run", "--rm", *mounted(directory), *as_user(), IMAGE),
        *("pyorchestrate", "create", "my-project", "--agent", "looping", "--yes"),
        *options,
    )
    project = directory / "my-project"
    (project / "agents" / "closing.py").write_text(CLOSING)
    with (project / "agents" / "__init__.py").open("a") as package:
        package.write("from agents.closing import Closing\n")
    manifest, script = project / "orchestrator.yaml", project / "starter.py"
    if manifest.exists():
        before = "deployments:\n"
        after = before + "  closing: {agent: Closing, replicas: 1}\n"
        replace_once(manifest, before, after)
    else:
        replace_once(script, "import HelloAgent", "import Closing, HelloAgent")
        before = 'orchestrator.apply(DeploymentSpec("hello", HelloAgent, replicas=1))'
        also = 'orchestrator.apply(DeploymentSpec("closing", Closing, replicas=1))'
        replace_once(script, before, f"{before}; {also}")
    return project


def replace_once(file: Path, before: str, after: str) -> None:
    text = file.read_text()
    assert text.count(before) == 1, f"{before!r} in {file.name}: {text}"
    file.write_text(text.replace(before, after))


def test_the_image_has_every_extra_and_nothing_of_its_build():
    extras = "pip check && python -c 'import fastapi, mcp, psycopg, yaml'"
    docker("run", "--rm", IMAGE, "sh", "-c", extras)
    places = ("/app", "/mnt", "/tmp", "/source", "/wheels", "/root/.cache")
    found = docker("run", "--rm", IMAGE, "find", *places, "-type", "f", check=False)

    # `find` also names the places that are not there.
    left = [line for line in found.stdout.splitlines() if line.startswith("/")]
    assert left == []


def test_an_empty_container_says_how_to_start():
    result = docker("run", "--rm", IMAGE, check=False)

    assert result.returncode == 1
    assert "orchestrator.yaml" in result.stdout
    assert "pyorchestrate create" in result.stdout


def test_create_writes_files_of_the_user(tmp_path):
    project = create(tmp_path)

    owners = {path.stat().st_uid for path in (project, *project.rglob("*"))}
    assert owners == {os.getuid()}


def test_a_manifest_project_runs_and_stops(tmp_path):
    project = create(tmp_path, "--gateway")
    with (
        built(project) as image,
        container(image, "--publish", "127.0.0.1::8001") as name,
    ):
        wait_for_line(name, WORKS)
        assert greeting(published(name, 8001)) == {"result": "Hello, world!"}
        assert "closing" in docker("exec", name, "pyorchestrate", "ps").stdout
        assert_stops_cleanly(name)


def test_a_script_project_stops_too(tmp_path):
    project = create(tmp_path, "--template", "python")
    (command,) = [code for code in blocks("dockerfile") if "FROM" not in code]
    dockerfile = block("dockerfile Dockerfile") + command
    with built(project, dockerfile) as image, container(image) as name:
        wait_for_line(name, WORKS)
        assert_stops_cleanly(name)


def test_a_project_without_a_gateway_runs_with_the_default_command(tmp_path):
    project = create(tmp_path)
    assert "gateway" not in (project / "orchestrator.yaml").read_text()
    with built(project) as image, container(image) as name:
        wait_for_line(name, WORKS)
        assert "gateway" not in docker("logs", name).stdout.lower()


def test_a_mounted_directory_runs_without_a_build(tmp_path):
    project = create(tmp_path)
    with container(IMAGE, *mounted(project), *as_user()) as name:
        wait_for_line(name, WORKS)
        assert_stops_cleanly(name)
    logs = [project / "logs", *(project / "logs").iterdir()]
    assert len(logs) > 1
    assert {path.stat().st_uid for path in logs} == {os.getuid()}


def test_the_command_port_is_closed_from_outside(tmp_path):
    project = create(tmp_path)
    with container(
        *(IMAGE, *mounted(project), *as_user()),
        *("--publish", "127.0.0.1::5555"),
    ) as name:
        wait_for_line(name, WORKS)
        assert "closing" in docker("exec", name, "pyorchestrate", "ps").stdout
        address = f"tcp://{published(name, 5555)}"
        outside = run_cli("ps", "--socket", address)
    # The proxy of Docker takes the connection, and finds nobody to pass it to.
    assert f"No answer from {address}" in outside.stdout + outside.stderr


@pytest.mark.parametrize(
    "line, command, answer",
    [
        ("requirements.txt", ("python", "-c", "import tomli_w; print('ok')"), "ok"),
        ("USER app", ("id", "-un"), "app"),
    ],
)
def test_the_other_dockerfiles_of_the_page(tmp_path, line, command, answer):
    project = create(tmp_path)
    (project / "requirements.txt").write_text("tomli-w\n")
    (dockerfile,) = [code for code in blocks("dockerfile") if line in code]
    with built(project, dockerfile) as image, container(image) as name:
        wait_for_line(name, WORKS)
        assert docker("exec", name, *command).stdout.strip() == answer
        assert_stops_cleanly(name)


def test_the_files_of_the_page_leave_out_the_environment(tmp_path):
    project = create(tmp_path)
    private = (".venv/bin/python", ".git/HEAD", "logs/hello.log", ".env")
    compiled = ("__pycache__/old.pyc", "agents/__pycache__/old.pyc")
    for path in (project / name for name in private + compiled):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("left out")

    with built(project) as image:
        found = docker("run", "--rm", image, "find", ".", "-type", "f").stdout

    inside = {line.removeprefix("./") for line in found.splitlines()}
    assert {"orchestrator.yaml", "agents/closing.py"} <= inside
    assert inside.isdisjoint(private + compiled)


def test_the_compose_file_of_the_page(tmp_path):
    project, name = create(tmp_path, "--gateway"), unique()
    for title in ("dockerfile Dockerfile", "text .dockerignore", "yaml compose.yaml"):
        (project / title.split()[1]).write_text(block(title))
    file = project / "compose.yaml"
    replace_once(file, "container_name: my-project", f"container_name: {name}")
    for port in (8000, 8001):
        replace_once(file, f"127.0.0.1:{port}:{port}", f"127.0.0.1::{port}")
    compose = ("compose", "--project-name", name)

    refused = docker(*compose, "config", check=False, cwd=project)
    assert refused.returncode != 0
    assert "choose a token" in refused.stdout

    secret = block("text .env")
    (project / ".env").write_text(secret)
    token = secret.strip().removeprefix("CONSOLE_TOKEN=")
    try:
        docker(*compose, "up", "--build", "--detach", cwd=project)
        wait_for_line(name, WORKS)
        assert greeting(published(name, 8001)) == {"result": "Hello, world!"}
        url = f"http://{published(name, 8000)}/api/workloads"
        allowed = {"Authorization": f"Bearer {token}"}
        # The console refuses the names it does not know: these two are its own.
        for host in ({}, {"Host": "localhost"}):
            call = urllib.request.Request(url, headers=allowed | host)
            assert "closing" in json.dumps(answer_of(call))
        with pytest.raises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(url, timeout=10)
        assert denied.value.code in (401, 403)
        assert_stops_cleanly(name)
    except BaseException:
        print(docker(*compose, "logs", check=False, cwd=project).stdout)
        raise
    finally:
        docker(*compose, "down", "--rmi", "local", "--volumes", cwd=project)


def test_the_mcp_server_answers_through_docker_exec(tmp_path):
    # Here, because without an image to test nobody needs the `mcp` extra.
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    config = json.loads(block("json claude_desktop_config.json"))
    server = config["mcpServers"]["pyorchestrate"]
    command = " ".join([server["command"], *server["args"]])
    assert f"claude mcp add pyorchestrate -- {command}\n" in PAGE.read_text("utf-8")
    project = create(tmp_path)

    async def workloads(name: str) -> str:
        args = [name if arg == "my-project" else arg for arg in server["args"]]
        params = StdioServerParameters(command=server["command"], args=args)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool("list_workloads", {})
        assert result.is_error is False
        return result.content[0].text

    with container(IMAGE, *mounted(project), *as_user()) as name:
        wait_for_line(name, WORKS)
        answer = asyncio.run(asyncio.wait_for(workloads(name), timeout=60))
    assert "closing" in answer
