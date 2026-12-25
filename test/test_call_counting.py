"""What the broker remembers of the calls, with real agents that call each other."""

from collections.abc import Iterator
from concurrent.futures import Future
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import Event, Thread
import time

import pytest

from PyOrchestrate import DeploymentSpec, Orchestrator, ServiceSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import CapabilityError, capability
from PyOrchestrate.core.orchestrator.call_ledger import Caller, Connection
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for

CONSUMER = Caller("workload", "consumer")


def connection(name: str = "identity", caller: Caller = CONSUMER) -> Connection:
    return Connection(caller, "reports", "workers", name)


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

        self.engine.apply(DeploymentSpec("workers", Worker, replicas))
        wait_for(lambda: self.engine.workload("workers").ready == replicas)

    def deploy_consumer(self, replicas: int = 1) -> None:
        requests = self.requests

        class Consumer(BaseThreadAgent):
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


@pytest.mark.parametrize(
    "client, name", [("mcp_server", "mcp_server"), ("mine", "other")]
)
def test_a_direct_call_names_the_client(ready, client, name):
    ready.engine.capability_broker.invoke(
        "workers", "identity", {}, allow_side_effects=False, client=client
    )

    direct = Connection(Caller("client", name), None, "workers", "identity")
    assert ready.traffic.calls[direct].count == 1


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
    ready.engine.capability_broker.invoke(
        "workers", "identity", {}, allow_side_effects=False
    )
    invoke_service(ready, "reports")
    with pytest.raises(CapabilityError):
        invoke_service(ready, "archive")

    traffic = ready.traffic
    assert (traffic.calls, traffic.running, traffic.refusals) == ({}, {}, {})


def test_calls_to_a_service_stay_out_of_the_history(ready):
    for _ in range(5):
        ready.call().result(5)

    events = ready.engine.capability_broker.event_store.last(1000)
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
