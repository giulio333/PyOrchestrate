"""The Service calls read in the code of an agent class."""

import pytest

from PyOrchestrate.core.agent import BaseThreadAgent, service_calls as module
from PyOrchestrate.core.agent.service_calls import service_calls


def read(cls: type) -> list[tuple[str | None, str | None]]:
    return [(call.service, call.capability) for call in service_calls(cls)]


@pytest.mark.parametrize(
    "body, expected",
    [
        (
            lambda self: self.call_service("reports", "summarize", {}),
            [("reports", "summarize")],
        ),
        (
            lambda self: self.call_service(
                service="reports", capability="summarize", args={}
            ),
            [("reports", "summarize")],
        ),
        (
            lambda self: self.call_service(
                capability="summarize", service="reports", args={}
            ),
            [("reports", "summarize")],
        ),
        (
            lambda self: self.call_service("reports", capability="summarize", args={}),
            [("reports", "summarize")],
        ),
        (
            lambda self: self.call_service("reports", args={}, capability="summarize"),
            [("reports", None)],
        ),
        (
            lambda self, pool: pool.submit(
                self.call_service, "reports", "summarize", {}
            ),
            [("reports", "summarize")],
        ),
        (
            lambda self, name: self.call_service("reports", name, {}),
            [("reports", None)],
        ),
        (
            lambda self, n: self.call_service("reports", "summarize", {"m": f"Hi {n}"}),
            [("reports", "summarize")],
        ),
        (
            lambda self, n: self.call_service(
                "reports", "summarize", self.call_service("store", "read", {"k": n})
            ),
            [("reports", "summarize"), ("store", "read")],
        ),
        (
            lambda self: self.call_service(self.config.target, "summarize", {}),
            [(None, None)],
        ),
        (
            lambda self, n: self.call_service("reports", f"summarize{n}", {}),
            [("reports", None)],
        ),
        (
            lambda self, n: self.call_service(f"reports{n}", "summarize", {}),
            [(None, None)],
        ),
        (
            lambda self, n: self.call_service("reports" + n, "summarize", {}),
            [(None, None)],
        ),
        (
            lambda self, x: self.call_service("a" if x else "b", "summarize", {}),
            [(None, None)],
        ),
        (lambda self: None, []),
    ],
)
def test_reads_the_names_or_says_it_cannot(body, expected):
    agent = type("Agent", (BaseThreadAgent,), {"work": body})

    assert read(agent) == expected


def unwrapped(function):
    """A decorator that does not say what it wraps."""

    def call(self):
        return function(self)

    return call


class Decorated(BaseThreadAgent):
    @unwrapped
    def work(self):
        self.call_service("reports", "summarize", {})


class Nested(BaseThreadAgent):
    def work(self):
        def inner():
            return self.call_service("store", "save", {})

        return inner


class Base(BaseThreadAgent):
    def work(self):
        self.call_service("old", "summarize", {})


class Inherits(Base):
    pass


class Replaces(Base):
    def work(self):
        self.call_service("new", "summarize", {})


class Extends(Base):
    def work(self):
        super().work()
        self.call_service("new", "summarize", {})


class Twice(BaseThreadAgent):
    def work(self):
        self.call_service("reports", "summarize", {})
        self.call_service("reports", "summarize", {})

    again = work


def test_tells_the_file_and_the_line():
    (call,) = service_calls(Base)

    assert call.file == "test_service_calls.py"
    assert call.line == Base.work.__code__.co_firstlineno + 1


@pytest.mark.parametrize(
    "agent, expected",
    [
        (Decorated, [("reports", "summarize")]),
        (Nested, [("store", "save")]),
        (Inherits, [("old", "summarize")]),
    ],
)
def test_looks_wherever_the_user_wrote(agent, expected):
    assert read(agent) == expected


def test_an_overridden_method_counts_only_if_it_is_called():
    assert read(Replaces) == [("new", "summarize")]
    assert sorted(read(Extends)) == [("new", "summarize"), ("old", "summarize")]


def test_the_same_call_is_told_once():
    first, second = service_calls(Twice)

    assert (first.line, second.line) == (
        Twice.work.__code__.co_firstlineno + 1,
        Twice.work.__code__.co_firstlineno + 2,
    )


def test_the_framework_is_left_out():
    assert service_calls(BaseThreadAgent) == ()


def test_a_class_that_cannot_be_read_gives_nothing(monkeypatch):
    def fail(code):
        raise RuntimeError("unknown instruction")

    monkeypatch.setattr(module, "_read", fail)

    class Unreadable(Base):
        pass

    assert service_calls(Unreadable) == ()


def test_is_kept_per_class():
    assert service_calls(Extends) is service_calls(Extends)
