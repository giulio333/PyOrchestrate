"""Expected errors of a capability, from its method to whoever calls it."""

from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime
import json
import math
import multiprocessing
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Lock
import time

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, ServiceSpec
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.capabilities import CapabilityError, ServiceError, capability
from test.test_internal_service import deploy, running_engine
from test.test_workload_lifecycle import wait_for


class NoCourier(ServiceError):
    """No courier is available now."""

    reason = "no_courier"


class OutOfStock(ServiceError):
    reason = "out_of_stock"

    def __init__(self, left: int) -> None:
        super().__init__(f"Only {left} left")


@dataclass
class Delays:
    mean: float


class Shipping(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Send a parcel")
    def send(self) -> str:
        raise NoCourier("No courier available", data={"retry_in": 30})

    @capability(description="Fail with a bug")
    def bug(self) -> str:
        raise RuntimeError("broken")

    @capability(description="Fail with an error of the framework")
    def gone(self) -> str:
        raise CapabilityError("gone", 404)

    @capability(description="Return a number that JSON has not")
    def delays(self) -> Delays:
        return Delays(math.nan)

    @capability(description="Turn an expected error into another one")
    def wrap(self) -> str:
        raise RuntimeError("x") from NoCourier("No courier available")

    @capability(description="Give data that cannot be sent")
    def bad_data(self) -> str:
        raise NoCourier("No courier available", data={1, 2})

    @capability(description="Spoil an error after it is made")
    def spoil(self, what: str) -> str:
        error = NoCourier("No courier available")
        if what == "reason":
            error.reason = "Not Valid"
        else:
            error.data = {"set": {1, 2}, "lock": Lock()}[what]
        raise error

    @capability(description="Raise an error that has an __init__ of its own")
    def own_init(self) -> str:
        raise OutOfStock(2)


class Orders(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Buy, and let the errors through")
    def buy(self) -> str:
        return self.call_service("shipping", "send", {})


COMMANDS: "Queue[tuple[Future, str, str]]" = Queue()


class Customer(BaseThreadAgent):
    def execute(self):
        super().execute()
        while not self.control_events.stop_event.is_set():
            try:
                future, service, name = COMMANDS.get(timeout=0.05)
            except Empty:
                continue
            try:
                future.set_result(self.call_service(service, name, {}))
            except Exception as error:
                future.set_exception(error)


@pytest.fixture(scope="module")
def shop():
    with running_engine() as engine:
        for name, agent in (("shipping", Shipping), ("orders", Orders)):
            engine.apply_service(ServiceSpec(name, name))
            deploy(engine, name, agent)
        deploy(engine, "customer", Customer)
        yield engine


def failure(service: str, name: str) -> CapabilityError:
    """What the customer catches when it calls that capability."""
    future: Future = Future()
    COMMANDS.put((future, service, name))
    error = future.exception(timeout=10)
    assert isinstance(error, CapabilityError)
    return error


def test_an_expected_error_reaches_the_caller(shop):
    error = failure("shipping", "send")
    assert type(error) is ServiceError
    assert str(error) == "No courier available"
    assert error.code == 422
    assert error.reason == "no_courier"
    assert error.data == {"retry_in": 30}


def test_it_goes_through_an_agent_as_it_was(shop):
    error = failure("orders", "buy")
    assert type(error) is ServiceError
    assert str(error) == "No courier available"
    assert (error.reason, error.data) == ("no_courier", {"retry_in": 30})


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("bug", "RuntimeError: broken"),
        ("gone", "CapabilityError: gone"),
        ("wrap", "RuntimeError: x"),
        (
            "delays",
            "CapabilityError: The capability returned a value that does not match "
            "its declared return type at 'result.mean': nan is not a finite number",
        ),
    ],
)
def test_any_other_exception_is_a_500_as_before(shop, name, text):
    error = failure("shipping", name)
    assert type(error) is CapabilityError
    assert (str(error), error.code) == (text, 500)
    assert (error.reason, error.data) == (None, None)


@pytest.mark.parametrize("data", [{1, 2}, float("nan"), datetime(2026, 1, 1)])
def test_data_must_be_json(data):
    with pytest.raises(TypeError, match="data"):
        ServiceError("x", data=data)


def test_data_that_is_not_json_is_a_bug_of_the_capability(shop):
    error = failure("shipping", "bad_data")
    assert (error.code, error.reason) == (500, None)
    assert "TypeError" in str(error) and "data" in str(error)


@pytest.mark.parametrize("what", ["set", "lock", "reason"])
def test_an_error_spoiled_after_it_is_made_is_a_bug_too(shop, what):
    started = time.monotonic()
    with pytest.raises(CapabilityError) as caught:
        shop.capability_broker.invoke_service(
            "shipping",
            "spoil",
            {"what": what},
            allow_side_effects=False,
            deadline=time.time() + 3,
        )
    assert time.monotonic() - started < 2
    assert type(caught.value) is CapabilityError and caught.value.code == 500
    assert ("reason" if what == "reason" else "data") in str(caught.value)
    # The replica is free again.
    assert failure("shipping", "send").reason == "no_courier"


def test_an_init_of_its_own_needs_no_data(shop):
    error = failure("shipping", "own_init")
    assert str(error) == "Only 2 left"
    assert (error.reason, error.data) == ("out_of_stock", None)


@pytest.mark.parametrize(
    "reason", ["", "Out", "out-of-stock", "1st", "a" * 65, "ok\n", 7, None]
)
def test_a_reason_is_checked_with_its_class(reason):
    with pytest.raises(ValueError, match="reason"):
        type("Wrong", (ServiceError,), {"reason": reason})


def test_a_reason_is_inherited():
    assert ServiceError("x").reason == "service_error"
    assert type("Later", (NoCourier,), {})("x").reason == "no_courier"


class ProcessShipping(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(15)

    @capability(description="Send a parcel")
    def send(self) -> str:
        class OnlyHere(ServiceError):
            reason = "only_here"

        raise OnlyHere("No courier available", data=[1, None])


class ProcessCustomer(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        output: Path

    def execute(self):
        super().execute()
        try:
            self.call_service("shipping", "send", {})
        except ServiceError as error:
            told = [str(error), error.reason, error.data]
            self.config.output.write_text(json.dumps(told))


def run_spawn_scenario(output: Path) -> None:
    multiprocessing.set_start_method("spawn")
    with running_engine() as engine:
        engine.apply_service(ServiceSpec("shipping", "shipping"))
        deploy(engine, "shipping", ProcessShipping)
        config = ProcessCustomer.Config(output=output)
        engine.apply(JobSpec("customer", AgentTemplate(ProcessCustomer, config)))
        wait_for(lambda: engine.workload("customer").result is not None)
        assert engine.workload("customer").result is OutcomeKind.SUCCEEDED


def test_between_spawned_processes(tmp_path):
    output = tmp_path / "told"
    completed = subprocess.run(
        [sys.executable, "-m", "test.test_expected_errors", str(output)],
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    told = json.loads(output.read_text())
    assert told == ["No courier available", "only_here", [1, None]]


if __name__ == "__main__":
    from test.test_expected_errors import run_spawn_scenario as run

    run(Path(sys.argv[1]))
