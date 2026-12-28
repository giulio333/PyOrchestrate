"""The tip for a capability that raises an expected error it does not list."""

import contextlib
from contextlib import suppress
import functools
import inspect
import sys

import pytest

from PyOrchestrate.core.agent import LoopingThreadAgent
from PyOrchestrate.core.agent.checks import Check, check_agent_class
from PyOrchestrate.core.capabilities import ServiceError, capability

here = sys.modules[__name__]


class OutOfStock(ServiceError):
    reason = "out_of_stock"


class Closed(ServiceError):
    reason = "closed"


class SoldOut(OutOfStock):
    """Has the reason of its base."""


def tips(cls: type) -> list[Check]:
    return [c for c in check_agent_class(cls) if c.code == "error-not-listed"]


class Forgets(LoopingThreadAgent):
    @capability(description="Take pieces")
    def take(self, quantity: int) -> int:
        if quantity > 2:
            raise OutOfStock("Only 2 left")
        return quantity


def test_a_tip_for_an_error_that_is_not_listed():
    (check,) = tips(Forgets)
    assert check.level == "tip"
    assert check.text == (
        "take() raises OutOfStock, which is not in its errors: "
        "who calls it cannot know."
    )
    lines, first = inspect.getsourcelines(Forgets.take)
    at = next(i for i, line in enumerate(lines) if "raise" in line)
    assert (check.file, check.line) == ("test_raised_errors.py", first + at)


class ForgetsMany(LoopingThreadAgent):
    @capability(description="Take pieces", errors=[])
    def take(self) -> int:
        self._check()
        raise here.OutOfStock("Only 2 left")

    def _check(self) -> None:
        try:
            self._again()
        except ValueError:
            raise Closed
        self._again()

    def _again(self) -> None:
        self._check()

    @capability(description="Count the pieces")
    def count(self) -> int:
        try:
            raise Closed("Closed today")
        finally:
            self.done = True


def test_one_tip_for_each_capability_with_all_its_errors():
    first, second = sorted(tips(ForgetsMany), key=lambda check: check.text)
    assert first.text.startswith("count() raises Closed, which is not")
    assert second.text.startswith(
        "take() raises Closed and OutOfStock, which are not in its errors"
    )


class Listed(LoopingThreadAgent):
    @capability(description="Take pieces", errors=[OutOfStock, Closed])
    def take(self) -> int:
        raise SoldOut("None left")


class RaisesInsideTry(LoopingThreadAgent):
    @capability(description="Take pieces")
    def take(self) -> int:
        try:
            self._check()
            raise OutOfStock("Only 2 left")
        except ServiceError:
            return 0

    def _check(self) -> None:
        raise Closed("Closed today")


KINDS: dict[str, type[ServiceError]] = {"closed": Closed}


class ChosenAtRunTime(LoopingThreadAgent):
    @capability(description="Take pieces")
    def take(self, code: str) -> int:
        if code == "again":
            for Closed in KINDS.values():
                raise Closed("Closed today")
        raise KINDS[code]("Closed today")


class RaisesTheBase(LoopingThreadAgent):
    @capability(description="Take pieces")
    def take(self) -> int:
        raise ServiceError("Something expected")


def refuse() -> None:
    raise Closed("Closed today")


class InAnotherFunction(LoopingThreadAgent):
    @capability(description="Take pieces")
    def take(self) -> int:
        def never() -> None:
            raise Closed("Closed today")

        refuse()
        return len([never])


def forgiving(method):
    @functools.wraps(method)
    def call(self) -> int:
        try:
            return method(self)
        except ServiceError:
            return 0

    return call


class UnderADecorator(LoopingThreadAgent):
    @capability(description="Take pieces")
    @forgiving
    def take(self) -> int:
        raise Closed("Closed today")

    @capability(description="Count the pieces")
    def count(self) -> int:
        return self._check()

    @forgiving
    def _check(self) -> int:
        raise Closed("Closed today")


class Suppressed(LoopingThreadAgent):
    @capability(description="Take pieces")
    def take(self) -> int:
        with contextlib.suppress(Closed):
            raise Closed("Closed today")
        with suppress(ServiceError):
            raise Closed("Closed today")
        return 0


class ABug(LoopingThreadAgent):
    @capability(description="Take pieces")
    def take(self) -> int:
        raise RuntimeError("broken")


class NoCapability(LoopingThreadAgent):
    def take(self) -> int:
        raise Closed("Closed today")


@pytest.mark.parametrize(
    "cls",
    [
        Listed,
        RaisesInsideTry,
        ChosenAtRunTime,
        RaisesTheBase,
        InAnotherFunction,
        UnderADecorator,
        Suppressed,
        ABug,
        NoCapability,
    ],
)
def test_no_tip_in_doubt(cls):
    assert tips(cls) == []


class UnderALock(LoopingThreadAgent):
    @capability(description="Take pieces")
    def take(self) -> int:
        with self._lock:
            raise Closed("Closed today")


def test_another_with_hides_nothing():
    assert len(tips(UnderALock)) == 1


def test_a_class_without_its_source_has_no_tip():
    made: dict = {"OutOfStock": OutOfStock, "capability": capability}
    made |= {"LoopingThreadAgent": LoopingThreadAgent, "__name__": "made"}
    exec(
        "class Made(LoopingThreadAgent):\n"
        "    @capability(description='Take pieces')\n"
        "    def take(self) -> int:\n"
        "        raise OutOfStock('x')\n",
        made,
    )
    assert tips(made["Made"]) == []
