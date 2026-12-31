"""What every command of the CLI prints goes through these functions."""

from datetime import datetime
import io
import sys

import pytest
from rich.text import Text

from PyOrchestrate._cli_screen import (
    clock,
    duration,
    plain_text,
    safe,
    show,
    show_failure,
    table,
)
from PyOrchestrate.utilities.names import short_agent

NOW = datetime(2026, 12, 30, 15, 0).timestamp()


def test_text_of_an_agent_is_never_markup_nor_a_control_sequence():
    assert safe("[red]x[/red]\x1b[2J\x07").plain == "[red]x[/red][2J"


def test_text_keeps_its_lines_and_tabs():
    assert safe("one\r\n\ttwo\n").plain == "one\n\ttwo\n"


@pytest.mark.parametrize(
    "name, shown",
    [
        ("sensor", "sensor"),
        ("collector-73e25593d3384441b4d96384780e6936", "collector-…780e6936"),
        # Not what the framework adds to the name of a workload.
        ("backup-20261230", "backup-20261230"),
    ],
)
def test_the_name_of_a_replica_is_shortened_as_in_the_console(name, shown):
    assert short_agent(name) == shown


@pytest.mark.parametrize(
    "seconds, told",
    [(0, "0 s"), (0.9, "0 s"), (59, "59 s"), (86, "1 min 26 s"), (7200, "2 h")],
)
def test_duration_has_the_two_largest_units(seconds, told):
    assert duration(seconds) == told


def test_clock_has_the_day_only_when_it_is_not_today():
    assert clock(datetime(2026, 12, 30, 14, 43).timestamp(), NOW) == "14:43"
    assert clock(datetime(2026, 12, 22, 9, 5).timestamp(), NOW) == "22 Dec 09:05"


def test_a_table_in_a_pipe_is_whole_and_has_no_escapes():
    long = "x" * 300
    text = plain_text(table(["NAME", "STATE"], [[long, Text("Ready", "green")]]))

    header, row = text.splitlines()
    assert header.split() == ["NAME", "STATE"]
    assert row == f"{long}  Ready"
    assert "\x1b" not in text


def test_a_narrow_terminal_keeps_the_state_readable():
    name = "a-deployment-with-a-really-long-name-" * 3
    rows = [[name, "3/3", "Waiting for a slot"]]

    text = plain_text(table(["NAME", "READY", "STATE"], rows), width=60)

    assert max(map(len, text.splitlines())) <= 60
    assert "Waiting for a slot" in text and "3/3" in text
    assert "".join(line.split()[0] for line in text.splitlines()[1:]) == name


def test_show_writes_plain_text_when_nobody_is_watching(capsys):
    show(safe("Ready", "green"))
    show(safe("Nothing answers", "red"), error=True)

    out, err = capsys.readouterr()
    assert (out, err) == ("Ready\n", "Nothing answers\n")


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)

    def install() -> Terminal:
        # In the test itself: pytest has a stdout of its own for each phase.
        screen = Terminal()
        monkeypatch.setattr(sys, "stdout", screen)
        return screen

    return install


def test_show_uses_the_named_colors_on_a_terminal(terminal):
    screen = terminal()
    show(safe("Ready", "green"))

    assert screen.getvalue() == "\x1b[32mReady\x1b[0m\n"


def test_no_color_is_respected(terminal, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    screen = terminal()
    show(safe("Ready", "green"))

    assert screen.getvalue() == "Ready\n"


def test_long_text_is_left_to_the_terminal_to_wrap(terminal, monkeypatch):
    monkeypatch.setenv("COLUMNS", "20")
    screen = terminal()
    show(safe("word " * 10))

    assert screen.getvalue().count("\n") == 1


def test_a_failure_has_a_sign_on_a_terminal(terminal):
    screen = terminal()
    show_failure("Agent ghost not found")
    assert screen.getvalue() == "\x1b[31m✕ Agent ghost not found\x1b[0m\n"


@pytest.mark.parametrize(
    "reason, told", [(None, "Error: Only 2 left"), ("few", "Error [few]: Only 2 left")]
)
def test_a_failure_in_a_pipe(capsys, reason, told):
    show_failure("Only 2 left", reason=reason)

    assert capsys.readouterr().out == f"{told}\n"


@pytest.mark.parametrize("text", ["x" * 25_000, "one\u2028two", "a\x0bb"])
def test_a_long_or_odd_text_stays_on_one_line_in_a_pipe(text):
    assert plain_text(safe(text)).count("\n") == 0
    assert len(plain_text(safe(text))) >= len(text) - 1
