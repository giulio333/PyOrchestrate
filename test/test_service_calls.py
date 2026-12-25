"""The Service calls read in the code of an agent class."""

from threading import Thread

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
            [("reports", "summarize")],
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
            [(None, "summarize")],
        ),
        (
            lambda self, n: self.call_service("reports", f"summarize{n}", {}),
            [("reports", None)],
        ),
        (
            lambda self, n: self.call_service(f"reports{n}", "summarize", {}),
            [(None, "summarize")],
        ),
        (
            lambda self, n: self.call_service("reports" + n, "summarize", {}),
            [(None, "summarize")],
        ),
        (
            lambda self, x: self.call_service("a" if x else "b", "summarize", {}),
            [(None, None)],
        ),
        (
            lambda self, n: self.call_service("reports{}".format(n), "summarize", {}),
            [(None, "summarize")],
        ),
        (
            lambda self: super(Base, self).call_service("reports", "summarize", {}),
            [("reports", "summarize")],
        ),
        # Keywords of a call in the arguments, not of this one.
        (
            lambda self: self.call_service(
                "audit", "record", dict(user="bob", service="reports")
            ),
            [("audit", "record")],
        ),
        (
            lambda self: self.call_service(
                "audit", "record", dict(capability="summarize", service="reports")
            ),
            [("audit", "record")],
        ),
        (
            lambda self: self.call_service(
                capability="summarize",
                service="reports",
                args=self.call_service("store", "read", {}),
            ),
            [("reports", "summarize"), ("store", "read")],
        ),
        # Passed on: only what follows it is for the call.
        (
            lambda self: Thread(
                target=self.call_service, name="caller", args=("reports", "save", {})
            ),
            [(None, None)],
        ),
        (
            lambda self, client: client.retry(self.call_service, password="hunter2"),
            [(None, None)],
        ),
        (
            lambda self, pool: pool.submit(self.call_service, "reports", name="x"),
            [("reports", None)],
        ),
        (
            lambda self, pool: pool.submit("first", self.call_service, "reports", "a"),
            [("reports", "a")],
        ),
        (lambda self: [self.call_service, "s3cr3t"], [(None, None)]),
        (lambda self: (self.call_service, "s3cr3t", self), [(None, None)]),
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


class Named(BaseThreadAgent):
    """Its method has the name of the capability it calls."""

    def save(self):
        self.call_service("old", "save", {})


class NamedReplaces(Named):
    def save(self):
        self.logger.info("save")
        self.other.save()
        self.call_service("new", "save", {})


class NamedExtends(Named):
    def save(self):
        super().save()


class NamedExtendsByName(Named):
    def save(self):
        Named.save(self)


class NamedExtendsOldStyle(Named):
    def save(self):
        super(NamedExtendsOldStyle, self).save()


class NamedRemoves(Named):
    save = None  # type: ignore[assignment]


class Twice(BaseThreadAgent):
    def work(self):
        self.call_service("reports", "summarize", {})
        self.call_service("reports", "summarize", {})

    again = work


class LaterKeywords(BaseThreadAgent):
    def bound(self):
        self.call_service("reports", "summarize", {})
        self.logger.bind(event="called", service="wrong").info("done")

    def swapped(self):
        self.call_service("reports", "summarize", {})
        self.logger.bind(capability="wrong", service="wrong").info("done")

    def handled(self):
        try:
            self.call_service("reports", "summarize", {})
        except Exception:
            self.report(kind="error", service="wrong")

    def report(self, **_):
        pass


def test_the_keywords_of_a_later_call_do_not_count():
    assert set(read(LaterKeywords)) == {("reports", "summarize")}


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


@pytest.mark.parametrize(
    "agent, expected",
    [
        (NamedReplaces, [("new", "save")]),
        (NamedRemoves, []),
        (NamedExtends, [("old", "save")]),
        (NamedExtendsByName, [("old", "save")]),
        (NamedExtendsOldStyle, [("old", "save")]),
    ],
)
def test_only_a_real_call_to_the_base_keeps_its_calls(agent, expected):
    assert read(agent) == expected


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

    monkeypatch.setattr(module, "_calls_in", fail)

    class Unreadable(Base):
        pass

    assert service_calls(Unreadable) == ()


def test_is_kept_per_class():
    assert service_calls(Extends) is service_calls(Extends)
