"""What `pyorchestrate create` writes: every variant is generated and really run."""

from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import urllib.request

import pytest

from PyOrchestrate.core.permissions import CommandPermissions
from PyOrchestrate.scaffold.project import (
    ProjectConflictError,
    ProjectOptions,
    render,
    write_project,
)
from test.processes import interrupt, interruptible
from test.submitting import free_port
from test.test_manifest_cli import ROOT, cli, environment, wait_status

VARIANTS = [
    (template, agent, gateway)
    for template in ("manifest", "python")
    for agent in ("periodic", "looping", "base")
    for gateway in (False, True)
    if not (agent == "base" and gateway)
]
LOCAL = {"create", "run", "validate"}
PERMISSIONS = {
    "scale": "scale_workload",
    "run-job": "run_job",
    "apply": "apply_manifest",
    "workloads": "list_workloads",
}


def contents(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): path.read_text()
        for path in directory.rglob("*")
        if path.is_file()
    }


def test_full_project_has_the_documented_files():
    files = {
        *("agents/__init__.py", "agents/hello.py"),
        *("plugins/__init__.py", "plugins/example.py", "tests/test_hello.py"),
        *("pyproject.toml", ".gitignore", "README.md"),
    }

    assert set(render(ProjectOptions())) == files | {"orchestrator.yaml"}
    assert set(render(ProjectOptions(template="python"))) == files | {"starter.py"}
    assert set(render(ProjectOptions(full=False))) == {
        *("agents/__init__.py", "agents/hello.py", "orchestrator.yaml")
    }


@pytest.mark.parametrize("template, agent, gateway", VARIANTS)
def test_generated_files_do_not_import_from_core(template, agent, gateway):
    files = render(ProjectOptions(template=template, agent=agent, gateway=gateway))

    assert [name for name, text in files.items() if "PyOrchestrate.core" in text] == []


def test_agent_with_a_capability_has_one_import_line():
    text = render(ProjectOptions(gateway=True))["agents/hello.py"]

    assert text.startswith(
        "from PyOrchestrate.agent import PeriodicThreadAgent, capability\n"
    )


def test_the_manifest_takes_only_the_agents_of_the_project(tmp_path):
    write_project(tmp_path, ProjectOptions())
    manifest = tmp_path / "orchestrator.yaml"
    command = cli("validate")
    own = subprocess.run(command, cwd=tmp_path, env=environment(), capture_output=True)
    (tmp_path / "agents/__init__.py").write_text(
        "from agents.hello import HelloAgent, PeriodicThreadAgent\n"
    )
    manifest.write_text(
        manifest.read_text().replace("HelloAgent", "PeriodicThreadAgent")
    )
    framework = subprocess.run(
        command, cwd=tmp_path, env=environment(), capture_output=True, text=True
    )

    assert own.returncode == 0, own.stderr
    assert framework.returncode != 0
    assert "PeriodicThreadAgent" in framework.stdout + framework.stderr


@pytest.mark.parametrize(
    "name, expected",
    [("My Project!", "my-project"), ("Città", "citta"), ("---", "project")],
)
def test_pyproject_gets_a_valid_name(name, expected):
    text = render(ProjectOptions(name=name))["pyproject.toml"]

    assert tomllib.loads(text)["project"]["name"] == expected


@pytest.mark.parametrize(
    "options, extras",
    [
        (ProjectOptions(), "[manifest]"),
        (ProjectOptions(gateway=True), "[manifest,web]"),
        (ProjectOptions(template="python"), ""),
        (ProjectOptions(template="python", gateway=True), "[web]"),
    ],
)
def test_project_depends_on_the_extras_it_needs(options, extras):
    project = tomllib.loads(render(options)["pyproject.toml"])["project"]

    source = "git+https://github.com/giulio333/PyOrchestrate.git"
    assert project["dependencies"] == [f"PyOrchestrate{extras} @ {source}"]


@contextmanager
def started(project: Path, template: str) -> Iterator[subprocess.Popen[bytes]]:
    command = cli("run") if template == "manifest" else [sys.executable, "starter.py"]
    env = environment()
    if template == "python":
        # `python starter.py` is what puts the project on the path.
        del env["PYTHONSAFEPATH"]
    with (project / "output.log").open("wb") as output:
        process = subprocess.Popen(
            command,
            cwd=project,
            env=env,
            stdout=output,
            stderr=output,
            **interruptible(),
        )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


@pytest.mark.parametrize("template, agent, gateway", VARIANTS)
def test_generated_project_runs(tmp_path, template, agent, gateway):
    port, http = free_port(), free_port()
    options = ProjectOptions(
        template=template, agent=agent, gateway=gateway, port=port, full=False
    )
    write_project(tmp_path, options)
    if gateway:
        entry = tmp_path / (
            "starter.py" if template == "python" else "orchestrator.yaml"
        )
        text = entry.read_text()
        assert text.count("8001") == 1
        entry.write_text(text.replace("8001", str(http)))

    with started(tmp_path, template) as process:
        if agent == "base":
            wait_status(port, "hello", result="succeeded")
        else:
            wait_status(port, "hello", ready=1)
        if gateway:
            call = urllib.request.Request(
                f"http://127.0.0.1:{http}/hello",
                json.dumps({"capability": "greet", "arguments": {}}).encode(),
                {"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(call, timeout=5) as answer:
                assert json.load(answer) == {"result": "Hello, world!"}
        assert process.poll() is None
        interrupt(process)
        assert process.wait(20) == 0
    log = (tmp_path / "output.log").read_text()
    assert "Hello, world!" in log and "Traceback" not in log


@pytest.mark.parametrize("agent", ["periodic", "looping", "base"])
def test_generated_test_passes(tmp_path, agent):
    write_project(tmp_path, ProjectOptions(agent=agent))

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=tmp_path,
        env=environment(),
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stdout
    assert "1 passed" in result.stdout


@pytest.mark.slow
def test_generated_code_type_checks(tmp_path):
    pytest.importorskip("mypy")
    failures = []
    for number, (template, agent, gateway) in enumerate(VARIANTS):
        project = tmp_path / str(number)
        options = ProjectOptions(template=template, agent=agent, gateway=gateway)
        write_project(project, options)
        result = subprocess.run(
            [
                *(sys.executable, "-m", "mypy", "--ignore-missing-imports"),
                *("--check-untyped-defs", "--python-version", "3.11"),
                *("--cache-dir", str(tmp_path / "cache"), "."),
            ],
            cwd=project,
            env=os.environ | {"MYPYPATH": str(ROOT)},
            capture_output=True,
            text=True,
        )
        assert result.returncode in (0, 1), result.stdout + result.stderr
        failures += [
            f"{options}: {line}"
            for line in result.stdout.splitlines()
            if re.match(r"(agents|plugins|tests|starter)\b.*error:", line)
        ]
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("allow", ["development", "production", "monitoring"])
@pytest.mark.parametrize("template, agent, gateway", VARIANTS)
def test_mentioned_commands_are_allowed(template, agent, gateway, allow):
    options = ProjectOptions(
        template=template, agent=agent, gateway=gateway, allow=allow
    )
    readme = render(options)["README.md"]
    mentioned = set(re.findall(r"pyorchestrate ([a-z-]+)", readme)) - LOCAL

    allowed = CommandPermissions.get_preset(allow)
    assert "ps" in mentioned
    assert {PERMISSIONS.get(name, name) for name in mentioned} <= allowed
    assert "$" not in readme


def test_conflicts_are_listed_and_nothing_is_written(tmp_path):
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "hello.py").write_text("mine")
    (tmp_path / "orchestrator.yaml").write_text("mine")
    before = contents(tmp_path)

    with pytest.raises(ProjectConflictError) as refused:
        write_project(tmp_path, ProjectOptions())

    assert refused.value.paths == ["agents/hello.py", "orchestrator.yaml"]
    assert contents(tmp_path) == before


@pytest.mark.parametrize("name", ["agents.py", "agents"])
def test_existing_agents_file_is_a_conflict(tmp_path, name):
    # The new package would hide the module, or could not be created.
    (tmp_path / name).write_text("mine")

    with pytest.raises(ProjectConflictError) as refused:
        write_project(tmp_path, ProjectOptions())

    assert refused.value.paths == [name]
    assert contents(tmp_path) == {name: "mine"}


def test_module_hidden_by_a_new_package_is_a_conflict(tmp_path):
    (tmp_path / "plugins.py").write_text("mine")

    with pytest.raises(ProjectConflictError) as refused:
        write_project(tmp_path, ProjectOptions())
    assert refused.value.paths == ["plugins.py"]

    # Without plugins/ nothing hides it.
    assert write_project(tmp_path, ProjectOptions(full=False)) == []


@pytest.mark.parametrize("template, agent, gateway", VARIANTS)
def test_readme_tells_when_a_change_needs_a_restart(template, agent, gateway):
    options = ProjectOptions(template=template, agent=agent, gateway=gateway)
    readme = render(options)["README.md"]

    assert "restart the project" in readme[readme.index("## Change it") :]
    assert ("pyorchestrate workloads" in readme) == (agent == "base")


@pytest.mark.parametrize(
    "template, allow, line",
    [
        ("manifest", "development", "allow: {cli: development, console: development}"),
        ("manifest", "monitoring", "allow: {cli: monitoring, console: development}"),
        (
            "python",
            "development",
            'allowed_commands={"cli": "development", "console": "development"}',
        ),
    ],
)
def test_the_readme_tells_how_to_let_the_console_change_things(template, allow, line):
    readme = render(ProjectOptions(template=template, allow=allow))["README.md"]
    assert f"`{line}`" in readme


def test_dangling_symlink_is_a_conflict(tmp_path):
    (tmp_path / "starter.py").symlink_to(tmp_path / "elsewhere.py")

    with pytest.raises(ProjectConflictError):
        write_project(tmp_path, ProjectOptions(template="python"))

    assert not (tmp_path / "elsewhere.py").exists()


def test_existing_project_files_are_left_alone(tmp_path):
    kept = [".gitignore", "README.md", "pyproject.toml"]
    for name in kept:
        (tmp_path / name).write_text("mine")

    assert write_project(tmp_path, ProjectOptions()) == kept

    written = contents(tmp_path)
    assert {written[name] for name in kept} == {"mine"}
    assert "agents/hello.py" in written


def test_package_ships_every_template():
    package = ROOT / "PyOrchestrate"
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    patterns = config["tool"]["setuptools"]["package-data"]["PyOrchestrate"]
    shipped = {path for pattern in patterns for path in package.glob(pattern)}
    templates = {p for p in (package / "scaffold/templates").iterdir() if p.is_file()}

    assert templates and templates <= shipped


@pytest.mark.parametrize("template", ["manifest", "python"])
def test_the_address_is_passed_only_when_the_commands_cannot_find_it(template):
    readme = render(ProjectOptions(template=template, port=5599))["README.md"]

    # The CLI reads the port of orchestrator.yaml by itself, and not that of a script.
    assert ("ps --socket tcp://127.0.0.1:5599" in readme) is (template == "python")
    assert ("--socket" in readme) is (template == "python")
