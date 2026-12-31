"""Real commands on a terminal of 60 columns, with long names."""

import os
import re
import select
import subprocess
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, ServiceSpec
from test.processes import needs_pty, pty
from test.test_agent_classes_command import running
from test.test_cli_complete import Stock
from test.test_cli_live import cli
from test.test_cli_tables import Breaks, Waits
from test.test_workload_lifecycle import wait_for

pytestmark = needs_pty

LONG = "temperature-sensor-of-the-north-garden-zone"


@pytest.fixture(scope="module")
def engine():
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec(LONG, AgentTemplate(Waits), 2))
        orchestrator.apply(DeploymentSpec("stock", AgentTemplate(Stock), 1))
        orchestrator.apply_service(ServiceSpec("shop-of-the-garden", "stock"))
        orchestrator.apply(JobSpec("cleanup", AgentTemplate(Breaks)))
        wait_for(lambda: orchestrator.workload(LONG).available == 2)
        wait_for(lambda: orchestrator.workload("stock").available == 1)
        wait_for(lambda: orchestrator.workload("cleanup").result is not None)
        yield orchestrator


def seen(engine, *args: str) -> list[str]:
    """Return what a command draws, once, without colors."""
    terminal, theirs = pty.openpty()
    process = subprocess.Popen(
        cli(engine, *args),
        stdin=theirs,
        stdout=theirs,
        stderr=theirs,
        env={**os.environ, "TERM": "xterm-256color", "COLUMNS": "60"},
    )
    os.close(theirs)
    output, deadline = b"", time.monotonic() + 15
    # `stats` goes on, but draws again only after a minute.
    while time.monotonic() < deadline:
        if not select.select([terminal], [], [], 0.6)[0]:
            if output:
                break
            continue
        try:
            chunk = os.read(terminal, 4096)
        except OSError:  # Linux: the other side is closed
            break
        if not chunk:
            break
        output += chunk
    process.kill()
    process.wait()
    os.close(terminal)
    text = re.sub(r"\x1b\[[\d;?]*[a-zA-Z]", "", output.decode()).replace("\r", "")
    return [line.rstrip() for line in text.split("\n")]


@pytest.mark.parametrize(
    "args, whole",
    [
        (["status"], ["2/2", "Ready", "RuntimeError: disk full", "Failed"]),
        (["status", LONG], ["Running", "is ready", "started", "REVISION"]),
        (
            ["workloads"],
            ["Deployment", "2/2", "Ready", "READY", "STATE", "RuntimeError"],
        ),
        (["ps"], ["AGENT", "Running", "STATE", "WORKLOAD"]),
        (["stats", "--interval", "60"], ["Running", "CPU", "MEMORY", "UPTIME"]),
        (["history"], ["agent_registered", "agent_error", "ERROR", "SEVERITY"]),
        (["capabilities"], ["READY", "1/1", "CAPABILITY", "levels", "What is left"]),
    ],
)
def test_nothing_that_matters_is_cut(engine, args, whole):
    lines = seen(engine, *args)
    text = "\n".join(lines)

    assert max(map(len, lines)) <= 60, text
    assert [word for word in whole if word not in text] == [], text


@pytest.mark.parametrize("command", ["status", "workloads", "ps", "stats"])
def test_a_long_name_goes_on_under_itself(engine, command):
    lines = seen(engine, command)

    first = next(i for i, line in enumerate(lines) if "● temperature-" in line)
    assert re.match(r"  [a-z]", lines[first + 1]), "\n".join(lines)
