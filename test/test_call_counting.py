"""What the broker remembers of the calls, with real agents that call each other."""

from collections.abc import Iterator
from concurrent.futures import Future
from dataclasses import dataclass, field
import os
from queue import Empty, Queue
from threading import Event, Thread, Timer
import time

import pytest

from PyOrchestrate import DeploymentSpec, Orchestrator, ServiceSpec
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.capabilities import (
    CapabilityError,
    ServiceError,
    capability,
)
from PyOrchestrate.core.orchestrator.call_ledger import Caller, Connection
from test.test_internal_service import running_engine
from test.submitting import invoke
from test.test_workload_lifecycle import wait_for

CONSUMER = Caller("workload", "consumer")


def connection(name: str = "identity", caller: Caller = CONSUMER) -> Connection:
    return Connection(caller, "reports", "workers", name)


class NoCourier(ServiceError):
    reason = "no_courier"


class Fragile(BaseProcessAgent):
    """Ends in the middle of a call."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="End at once")
    def crash(self) -> None:
        os._exit(1)


class Stubborn(BaseProcessAgent):
    """Does not stop in time, so it is terminated."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Last longer than the stop", timeout=30)
    def sleep(self) -> None:
        time.sleep(30)


@dataclass
class Scene:
    """An engine with a `consumer` that makes the calls a test asks for."""

    engine: Orchestrator
    requests: Queue = field(default_factory=Queue)
    entered: Event = field(default_factory=Event)
    release: Event = field(default_factory=Event)

    @property
    def traffic(self):
        return self.engine.capability_broker.traffic()

    def call(self, name: str = "identity", service: str = "reports", **options):
        """Have the consumer make a call; the answer is a Future."""
        future: Future = Future()
        self.requests.put((future, service, name, options))
        return future

    def hold(self, **options) -> Future:
        """Have the consumer make a call that lasts until `release`."""
        future = self.call("hold", **options)
        assert self.entered.wait(5)
        return future

    def deploy_workers(self, replicas: int = 1) -> None:
        scene = self

        class Worker(BaseThreadAgent):
            def execute(self):
                super().execute()
                self.control_events.stop_event.wait()

            @capability(description="Who answers")
            def identity(self) -> str:
                return self.name

            @capability(description="Last until told")
            def hold(self) -> str:
                scene.entered.set()
                assert scene.release.wait(10)
                return "held"

            @capability(description="Raise")
            def explode(self) -> None:
                raise RuntimeError("no")

            @capability(description="Raise an expected error")
            def refuse(self) -> None:
                raise NoCourier("Nobody is free", data={"token": "s3cr3t"})

            @capability(description="Break its own promise")
            def lie(self) -> int:
                return "text"  # type: ignore[return-value]

        self.engine.apply(DeploymentSpec("workers", Worker, replicas))
        wait_for(lambda: self.engine.workload("workers").ready == replicas)

    def deploy_middle(self, name: str, service: str, stops_in: float = 0) -> None:
        """Deploy an agent that passes each call on to another Service."""

        class Middle(BaseThreadAgent):
            def execute(self):
                super().execute()
                self.control_events.stop_event.wait()

            def on_stop(self):
                time.sleep(stops_in)

            @capability(description="Stop, and ask the next one")
            def give_up(self) -> str:
                Timer(0.3, self.stop).start()
                return self.hold()

            @capability(description="Ask the next one")
            def hold(self) -> str:
                return self.call_service(service, "hold", {}, timeout=20)

        self.engine.apply_service(ServiceSpec(name, name))
        self.engine.apply(DeploymentSpec(name, Middle, 1))
        wait_for(lambda: self.engine.workload(name).ready == 1)

    def deploy_consumer(self, replicas: int = 1, stops_in: float = 0) -> None:
        requests = self.requests

        class Consumer(BaseThreadAgent):
            def on_stop(self):
                time.sleep(stops_in)

            def answer(self, future, service, name, options):
                try:
                    future.set_result(self.call_service(service, name, {}, **options))
                except Exception as error:
                    future.set_exception(error)

            def execute(self):
                super().execute()
                while not self.control_events.stop_event.is_set():
                    try:
                        request = requests.get(timeout=0.02)
                    except Empty:
                        continue
                    # On a thread of its own, so that two can be in progress.
                    Thread(target=self.answer, args=request, daemon=True).start()

        self.engine.apply(DeploymentSpec("consumer", Consumer, replicas))
        wait_for(lambda: self.engine.workload("consumer").ready == replicas)


@pytest.fixture
def scene() -> Iterator[Scene]:
    with running_engine() as engine:
        scene = Scene(engine)
        engine.apply_service(ServiceSpec("reports", "workers"))
        try:
            yield scene
        finally:
            scene.release.set()


@pytest.fixture
def ready(scene: Scene) -> Scene:
    scene.deploy_consumer()
    scene.deploy_workers()
    return scene


def code_of(future: Future) -> int:
    with pytest.raises(CapabilityError) as caught:
        future.result(5)
    return caught.value.code


def test_the_replicas_of_a_workload_are_one_caller(scene):
    scene.deploy_consumer(replicas=2)
    scene.deploy_workers()
    before = time.time()
    # Taken by either replica.
    for _ in range(6):
        scene.call().result(5)

    calls = scene.traffic.calls
    assert set(calls) == {connection()}
    assert calls[connection()].count == 6
    assert before <= calls[connection()].last <= time.time()


def test_a_call_that_waited_in_line_counts_once(ready):
    held = ready.hold()
    waiting = ready.call()
    time.sleep(0.3)  # Tried again and again meanwhile.
    assert connection() not in ready.traffic.calls
    ready.release.set()
    held.result(5)
    waiting.result(5)

    assert ready.traffic.calls[connection()].count == 1
    assert ready.traffic.refusals == {}


def test_a_call_that_expires_in_line_is_refused(ready):
    ready.hold()
    assert code_of(ready.call(timeout=0.2)) == 504

    wait_for(lambda: ready.traffic.refusals)
    refusals = ready.traffic.refusals[CONSUMER, "reports"]
    assert (refusals.count, refusals.code) == (1, 504)
    assert connection() not in ready.traffic.calls


def test_a_service_that_does_not_exist_is_a_refusal(ready):
    assert code_of(ready.call(service="archive")) == 404

    refusals = ready.traffic.refusals
    assert set(refusals) == {(CONSUMER, "archive")}
    assert (
        refusals[CONSUMER, "archive"].count,
        refusals[CONSUMER, "archive"].code,
    ) == (
        1,
        404,
    )
    assert ready.traffic.calls == {}


def test_refused_while_the_other_starts_then_served(scene):
    scene.deploy_consumer()
    assert code_of(scene.call()) == 409
    scene.deploy_workers()
    scene.call().result(5)

    traffic = scene.traffic
    assert traffic.refusals[CONSUMER, "reports"].code == 409
    assert traffic.calls[connection()].last > traffic.refusals[CONSUMER, "reports"].last


def test_an_error_of_the_capability_is_not_a_refusal(ready):
    assert code_of(ready.call("explode")) == 500

    assert ready.traffic.calls[connection("explode")].count == 1
    assert ready.traffic.refusals == {}


def test_a_call_runs_until_it_is_answered(ready):
    held = ready.hold()
    assert ready.traffic.running == {connection("hold"): 1}

    ready.release.set()
    held.result(5)
    assert ready.traffic.running == {}


def test_a_caller_that_gave_up_counts_once(ready):
    assert code_of(ready.hold(timeout=0.3)) == 504
    wait_for(lambda: not ready.traffic.running)

    # The replica is still at it.
    assert ready.engine.capability_broker._executing
    assert ready.traffic.calls[connection("hold")].count == 1
    assert ready.traffic.refusals == {}


def test_a_client_names_itself(ready):
    invoke(ready.engine, "reports", "identity", client="mcp_server")

    client = Caller("client", "mcp_server")
    assert ready.traffic.calls[connection(caller=client)].count == 1


def invoke_service(scene: Scene, service: str, **options):
    return scene.engine.capability_broker.invoke_service(
        service,
        "identity",
        {},
        allow_side_effects=False,
        deadline=time.time() + 5,
        **options,
    )


def test_a_route_names_itself(ready):
    route = Caller("route", "/reports")
    invoke_service(ready, "reports", route="/reports")
    with pytest.raises(CapabilityError):
        invoke_service(ready, "archive", route="/reports")

    assert set(ready.traffic.calls) == {connection(caller=route)}
    assert ready.traffic.refusals[route, "archive"].code == 404


def test_the_wait_of_a_route_is_not_a_refusal(ready):
    with pytest.raises(CapabilityError) as caught:
        ready.engine.capability_broker.invoke_service(
            "reports",
            "hold",
            {},
            allow_side_effects=False,
            deadline=time.time() + 0.3,
            route="/reports",
        )

    assert caught.value.code == 504
    assert ready.traffic.refusals == {}


def test_without_a_name_nothing_is_kept(ready):
    invoke(ready.engine, "reports", "identity")
    invoke_service(ready, "reports")
    with pytest.raises(CapabilityError):
        invoke_service(ready, "archive")

    traffic = ready.traffic
    assert (traffic.calls, traffic.running, traffic.refusals) == ({}, {}, {})


def test_calls_to_a_service_stay_out_of_the_history(ready):
    for _ in range(5):
        ready.call().result(5)

    events = ready.engine.event_bus.event_store.last(1000)
    assert [event for event in events if event.category == "capability"] == []


@pytest.mark.parametrize("stop", ["scale", "remove"])
def test_a_caller_stopped_while_in_line_was_refused(ready, stop):
    broker = ready.engine.capability_broker
    ready.hold()
    waiting = ready.call(timeout=10)
    wait_for(lambda: broker._queued)
    if stop == "scale":
        ready.engine.scale("consumer", 0)
    else:
        ready.engine.remove("consumer")
    assert code_of(waiting) == 503

    wait_for(lambda: broker.traffic().refusals)
    refusals = broker.traffic().refusals[CONSUMER, "reports"]
    assert (refusals.count, refusals.code) == (1, 503)


def outcomes(scene: Scene, name: str):
    calls = scene.traffic.calls[connection(name)]
    return calls.expected, calls.failed


def test_an_expected_error_is_counted_apart(ready):
    before = time.time()
    for _ in range(2):
        assert code_of(ready.call("refuse")) == 422
    ready.call().result(5)

    expected, failed = outcomes(ready, "refuse")
    assert (expected.count, expected.reason) == (2, "no_courier")
    assert expected.message == "Nobody is free"
    assert before <= expected.last <= time.time()
    assert failed is None
    assert outcomes(ready, "identity") == (None, None)


@pytest.mark.parametrize("name, text", [("explode", "RuntimeError: no"), ("lie", "")])
def test_a_bug_is_a_failure(ready, name, text):
    assert code_of(ready.call(name)) == 500

    expected, failed = outcomes(ready, name)
    assert expected is None
    assert failed.count == 1 and text in failed.message


def test_a_call_out_of_time_failed(ready):
    assert code_of(ready.hold(timeout=1)) == 504
    wait_for(lambda: outcomes(ready, "hold")[1])
    ready.release.set()
    # The late answer is not a second outcome.
    ready.call().result(5)

    assert outcomes(ready, "hold")[1].count == 1


def test_a_replica_that_ends_by_itself_failed(scene):
    scene.deploy_consumer()
    scene.engine.apply(DeploymentSpec("workers", Fragile, 1))
    wait_for(lambda: scene.engine.workload("workers").ready == 1)
    assert code_of(scene.call("crash", timeout=10)) == 502

    expected, failed = outcomes(scene, "crash")
    assert (expected, failed.count) == (None, 1)


def test_concurrent_calls_are_all_counted(scene):
    scene.deploy_consumer()
    scene.deploy_workers(replicas=3)
    names = ["refuse", "explode", "identity"] * 5
    futures = [scene.call(name) for name in names]
    for future in futures:
        future.exception(10)

    assert outcomes(scene, "refuse")[0].count == 5
    assert outcomes(scene, "explode")[1].count == 5
    assert outcomes(scene, "identity") == (None, None)


def total_outcomes(scene: Scene) -> list:
    calls = scene.traffic.calls.values()
    return [item for call in calls for item in (call.expected, call.failed) if item]


def test_a_caller_stopped_on_purpose_did_not_fail(ready):
    held = ready.hold()
    ready.engine.scale("consumer", 0)
    assert code_of(held) == 503
    wait_for(lambda: not ready.traffic.running)

    ready.release.set()
    wait_for(lambda: not ready.engine.capability_broker._executing)
    assert total_outcomes(ready) == []


@pytest.mark.parametrize("stopped", ["first", "second"])
def test_an_agent_stopped_in_the_middle_did_not_fail(ready, stopped):
    ready.deploy_middle("second", "reports")
    ready.deploy_middle("first", "second")
    held = ready.hold(service="first", timeout=10)
    ready.engine.scale(stopped, 0)
    # As before: the count is all that changes.
    assert code_of(held) == 500

    ready.release.set()
    wait_for(lambda: not ready.engine.capability_broker._executing)
    assert total_outcomes(ready) == []


def test_a_call_out_of_time_while_its_caller_stops_did_not_fail(scene):
    scene.deploy_consumer(stops_in=2)
    scene.deploy_workers()
    held = scene.hold(timeout=1)
    scene.engine.scale("consumer", 0)

    assert code_of(held) == 504
    wait_for(lambda: not scene.traffic.running)
    assert total_outcomes(scene) == []


def test_an_agent_that_stops_by_itself_in_the_middle_failed(ready):
    ready.deploy_middle("second", "reports")
    assert code_of(ready.call("give_up", service="second", timeout=5)) == 500

    call = Connection(CONSUMER, "second", "second", "give_up")
    assert ready.traffic.calls[call].failed.count == 1


def test_an_agent_stopped_while_its_call_waits_did_not_fail(ready):
    ready.hold()
    # The answer about its call comes before the agent knows that it stops.
    ready.deploy_middle("second", "reports", stops_in=0.5)
    waiting = ready.call("hold", service="second", timeout=10)
    wait_for(lambda: ready.engine.capability_broker._queued)
    ready.engine.scale("second", 0)

    assert code_of(waiting) == 500
    assert total_outcomes(ready) == []


def test_a_replica_terminated_on_purpose_did_not_fail():
    with running_engine(agent_stop_timeout=0.5) as engine:
        engine.apply_service(ServiceSpec("reports", "workers"))
        scene = Scene(engine)
        scene.deploy_consumer()
        engine.apply(DeploymentSpec("workers", Stubborn, 1))
        wait_for(lambda: engine.workload("workers").ready == 1)
        held = scene.call("sleep", timeout=20)
        wait_for(lambda: scene.traffic.running)
        engine.remove("workers")

        assert code_of(held) == 502
        assert total_outcomes(scene) == []


def test_the_end_of_the_orchestrator_is_not_a_failure(ready):
    ready.hold()
    broker = ready.engine.capability_broker
    broker.close()

    assert total_outcomes(ready) == []
