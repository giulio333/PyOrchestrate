"""`pyorchestrate logs`, with what real agents write."""

from collections.abc import Callable, Iterator
from itertools import islice
import json
import re
import signal
import subprocess
import sys

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator
from PyOrchestrate._cli_logs import (
    NewStart,
    SilentOrchestrator,
    _Printer,
    log_line,
    pages,
)
from PyOrchestrate._cli_screen import plain_text
from PyOrchestrate.agent import BaseThreadAgent
from PyOrchestrate.cli import CLIApplication
from PyOrchestrate.core.utilities.command_handler import CommandHandler
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from test.test_agent_classes_command import running
from test.test_workload_lifecycle import wait_for


class Writer(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        for number in range(5):
            self.logger.warning(f"slow answer {number}")
        self.logger.error("[red]gone[/red]\x1b[2J\nsecond line")
        self.control_events.stop_event.wait()


class Quiet(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        pass

    def execute(self) -> None:
        super().execute()
        self.control_events.stop_event.wait()


def asking(engine: Orchestrator) -> Callable[[str, list], dict]:
    handler = CommandHandler(engine)

    def ask(command: str, args: list) -> dict:
        message = ServiceMessage.create_command("cli", command, args)
        return handler.execute_command_msg(message).payload

    return ask


def written(engine: Orchestrator, text: str) -> bool:
    return bool(asking(engine)("logs", [{"text": text}])["data"]["lines"])


@pytest.fixture(scope="module")
def engine() -> Iterator[Orchestrator]:
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("sensor", AgentTemplate(Writer), 1))
        orchestrator.apply(DeploymentSpec("export", AgentTemplate(Writer), 1))
        wait_for(lambda: orchestrator.workload("sensor").available == 1)
        wait_for(lambda: orchestrator.workload("export").available == 1)
        wait_for(lambda: written(orchestrator, "second line"))
        yield orchestrator


@pytest.fixture
def run(engine, capfd):
    def execute(*args: str, address: str | None = None) -> tuple[str, str]:
        capfd.readouterr()
        address = address or engine.config.command_zmq_address
        CLIApplication().run(["logs", *args, "--socket", address])
        return capfd.readouterr()

    return execute


def test_the_last_lines_of_a_workload(run):
    out, _ = run("sensor", "--level", "warning", "--last", "3")

    *slow, gone, second = out.splitlines()
    assert [line.split(maxsplit=3)[1:] for line in slow] == [
        ["WARNING", "sensor", "slow answer 3"],
        ["WARNING", "sensor", "slow answer 4"],
    ]
    assert re.match(r"\d\d:\d\d:\d\d  WARNING ", slow[0])
    # Neither markup nor a sequence, and in line with the message.
    assert gone.endswith("[red]gone[/red][2J")
    assert second.index("second") == gone.index("[red]")


@pytest.mark.parametrize("level", ["warning", "WARNING", "Warning"])
def test_the_level_is_read_in_any_case(run, level):
    out, _ = run("--level", level)
    assert "WARNING" in out and "DEBUG" not in out


def test_text_to_look_for(run):
    out, _ = run("--grep", "ANSWER 2")
    assert len(out.splitlines()) == 2


def test_json_has_one_line_for_each_line(run):
    out, _ = run("sensor", "--level", "error", "--format", "json")

    (line,) = [json.loads(text) for text in out.splitlines()]
    assert (line["workload"], line["level"]) == ("sensor", "ERROR")
    assert line["message"] == "[red]gone[/red]\x1b[2J\nsecond line"


def test_a_level_that_does_not_exist(run):
    assert "Error: Level 'LOUD' does not exist" in run("--level", "loud")[0]


def test_a_name_nobody_has(run):
    out, _ = run("ghost")
    assert out.splitlines()[0] == "Error: No workload or agent is called 'ghost'"


def test_a_replica_can_be_named_too(engine, run):
    engine.scale("sensor", 2)
    replica = wait_for(
        lambda: next(
            (a.name for a in engine.memory.agents if a.name.startswith("sensor-")), None
        )
    )
    wait_for(lambda: asking(engine)("logs", [{"agent": replica}])["data"]["count"] > 5)

    out, _ = run(replica, "--last", "1000")

    short = f"sensor-…{replica[-8:]}"
    names = {line.split()[2] for line in out.splitlines() if line[0].isdigit()}
    assert names == {short}


def test_logs_that_are_not_allowed_say_how_to_allow_them(run):
    with running(allowed_commands="production") as orchestrator:
        out, _ = run(address=orchestrator.config.command_zmq_address)

    assert out.splitlines()[0] == "Error: This orchestrator does not allow the logs"
    assert "allow: development" in out and "allowed_commands" in out


def test_following_goes_on_from_the_last_line(engine):
    ask = asking(engine)
    follow = pages(ask, {"workload": "export", "limit": 2}, follow=True, pause=0.01)
    first = next(follow)
    assert len(first["lines"]) == 2

    engine.scale("export", 0)
    engine.scale("export", 1)
    later: list[dict] = []
    while not any("second line" in line["message"] for line in later):
        later += next(follow)["lines"]

    seqs = [line["seq"] for line in first["lines"] + later]
    assert seqs == sorted(set(seqs))


def test_following_starts_again_with_another_orchestrator():
    current: list = []

    def ask(command: str, args: list) -> dict:
        return current[-1](command, args)

    with running() as first:
        first.apply(DeploymentSpec("sensor", AgentTemplate(Writer), 1))
        wait_for(lambda: written(first, "second line"))
        current.append(asking(first))
        follow = pages(ask, {"limit": 1}, follow=True, pause=0.01)
        assert len(next(follow)["lines"]) == 1
    with running() as second:
        second.apply(DeploymentSpec("sensor", AgentTemplate(Writer), 1))
        wait_for(lambda: written(second, "second line"))
        current.append(asking(second))
        notice, page = islice(follow, 2)

    assert isinstance(notice, NewStart)
    # All of it, and not what comes after the numbers of the first one.
    assert "slow answer 0" in [line["message"] for line in page["lines"]]


class Floods(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        for number in range(1500):
            self.logger.info(f"line {number}")
        self.control_events.stop_event.wait()


def test_what_a_restart_leaves_out_is_told(capfd):
    current: list = []

    def ask(command: str, args: list) -> dict:
        return current[-1](command, args)

    with running() as first:
        first.apply(DeploymentSpec("sensor", AgentTemplate(Writer), 1))
        wait_for(lambda: written(first, "second line"))
        current.append(asking(first))
        follow = pages(ask, {"limit": 1}, follow=True, pause=0.01)
        printer = _Printer(as_json=False)
        printer.page(next(follow))
    with running(logs_lines_per_agent=1000) as second:
        second.apply(DeploymentSpec("sensor", AgentTemplate(Floods), 1))
        wait_for(lambda: written(second, "line 1499"))
        current.append(asking(second))
        printer.event(next(follow))
        capfd.readouterr()
        page = next(follow)
        printer.page(page)

    out, err = capfd.readouterr()
    missing = page["count"] - len(page["lines"])
    assert missing > 0 and f"{missing} lines skipped" in err


def test_a_first_reading_without_lines_says_so(run):
    with running() as orchestrator:
        orchestrator.apply(DeploymentSpec("idle", AgentTemplate(Quiet), 0))
        address = orchestrator.config.command_zmq_address
        assert run("idle", address=address) == ("", "No lines to show\n")


def test_a_refusal_in_json(run):
    with running(allowed_commands="production") as orchestrator:
        address = orchestrator.config.command_zmq_address
        out, _ = run("--format", "json", address=address)
    assert json.loads(out)["code"] == 403

    assert json.loads(run("ghost", "--format", "json")[0])["code"] == 404


def test_an_orchestrator_that_stops_is_told_once(engine):
    answering = asking(engine)
    silent = iter([False, True, True, True, False])

    def ask(command: str, args: list) -> dict:
        if next(silent, False):
            raise RuntimeError("No answer")
        return answering(command, args)

    follow = pages(ask, {"limit": 1}, follow=True, pause=0.001)
    kinds = [type(item) for item in islice(follow, 2)]
    assert kinds == [dict, SilentOrchestrator]
    engine.scale("export", 0)
    assert isinstance(next(follow), dict)


def test_the_first_answer_must_come():
    def ask(command: str, args: list) -> dict:
        raise RuntimeError("No answer")

    with pytest.raises(RuntimeError):
        next(pages(ask, {}, follow=True))


LINE = {
    "seq": 1,
    "t": 1_800_000_000.0,
    "level": "ERROR",
    "level_no": 40,
    "agent": "a",
    "workload": "a",
    "message": "broken",
    "trace": "Traceback:\n  boom",
    "cut": True,
    "not_received": 0,
}


def test_a_trace_follows_its_message():
    first, *trace = plain_text(log_line(LINE)).splitlines()

    assert first.endswith("broken")
    assert [line.strip() for line in trace] == ["Traceback:", "boom", "… (cut)"]
    assert re.match(r"\d+ \w{3} \d\d:\d\d:\d\d  ", first), "the day of an old line"


def test_a_pipe_that_closes_ends_the_command(engine):
    address = engine.config.command_zmq_address
    command = [sys.executable, "-m", "PyOrchestrate.cli", "logs", "--socket", address]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdout and process.stderr
    process.stdout.close()

    assert process.wait(10) in (0, 1)
    assert process.stderr.read() == b""
    process.stderr.close()


def test_ctrl_c_ends_following_without_a_traceback(engine):
    address = engine.config.command_zmq_address
    process = subprocess.Popen(
        [sys.executable, "-m", "PyOrchestrate.cli"]
        + ["logs", "-f", "--socket", address],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        # A shell makes what it runs in the background ignore it.
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    assert process.stdout is not None
    process.stdout.readline()
    process.send_signal(signal.SIGINT)

    _, errors = process.communicate(timeout=10)
    assert (process.returncode, errors) == (0, "")
