"""Calls handed to the broker with a reply of their own, as a client makes them."""

from collections.abc import Iterator
from contextlib import contextmanager
from threading import Event, Lock
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator, ServiceSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import CapabilityError, capability
from PyOrchestrate.core.orchestrator.call_ledger import Caller
from PyOrchestrate.core.orchestrator.service_call import Outcome, ServiceCall
from test.test_workload_lifecycle import wait_for

pytestmark = pytest.mark.slow

STARTED: list[str] = []
"""The key of each held call that is running or has run."""
RELEASED: dict[str, Event] = {}
LOCK = Lock()


def door(key: str) -> Event:
    with LOCK:
        return RELEASED.setdefault(key, Event())


class Worker(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Run until released", timeout=10)
    def hold(self, key: str) -> str:
        STARTED.append(key)
        door(key).wait(10)
        return key

    @capability(description="Take some time", timeout=2.0)
    def nap(self, seconds: float) -> str:
        STARTED.append("nap")
        time.sleep(seconds)
        return "rested"

    @capability(description="Start from the beginning", side_effects=True)
    def reset(self) -> None:
        pass


class Collected:
    """A reply that keeps every outcome it gets: there must be one."""

    def __init__(self) -> None:
        self.outcomes: list[Outcome] = []

    def send(self, outcome: Outcome) -> None:
        self.outcomes.append(outcome)

    def one(self) -> Outcome:
        wait_for(lambda: self.outcomes)
        assert len(self.outcomes) == 1
        return self.outcomes[0]

    def code(self) -> int:
        error = self.one().error
        assert error is not None
        return error.code


def call(engine: Orchestrator, name: str = "hold", service="reports", **options):
    """Submit a call; ``key``, or the name of its argument, is for the capability."""
    reply = Collected()
    args = options.pop("args", None) or {"key": options.pop("key", "a")}
    engine.capability_broker.submit(
        ServiceCall(service, name, args, False, reply, **options)
    )
    return reply


@contextmanager
def workers(replicas: int, **config) -> Iterator[Orchestrator]:
    STARTED.clear()
    RELEASED.clear()
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=6, **config)
    )
    engine.start()
    try:
        engine.apply_service(ServiceSpec("reports", "workers"))
        engine.apply(DeploymentSpec("workers", AgentTemplate(Worker), replicas))
        wait_for(lambda: engine.workload("workers").ready == replicas)
        yield engine
    finally:
        for event in list(RELEASED.values()):
            event.set()
        engine.shutdown()


def names(engine: Orchestrator) -> list[str]:
    return sorted(entry.name for entry in engine.memory.agents)


def test_calls_go_to_free_replicas_then_wait():
    with workers(3) as engine:
        held = {key: call(engine, key=key) for key in "abc"}
        wait_for(lambda: sorted(STARTED) == ["a", "b", "c"])
        fourth = call(engine, key="d")
        time.sleep(0.2)
        assert fourth.outcomes == [] and "d" not in STARTED
        for key in "abcd":
            door(key).set()
        assert {reply.one().replica for reply in held.values()} == set(names(engine))
        assert fourth.one().result == "d"


def test_exact_replica_free_and_busy():
    with workers(2) as engine:
        last = names(engine)[-1]
        first = call(engine, key="a", replica=last)
        wait_for(lambda: STARTED == ["a"])
        second = call(engine, key="b", replica=last)
        time.sleep(0.2)
        # The other replica is free, and is not the one that was asked for.
        assert second.outcomes == [] and STARTED == ["a"]
        door("a").set()
        door("b").set()
        assert [first.one().replica, second.one().replica] == [last, last]


def test_exact_replica_refusals():
    with workers(1) as engine:
        assert call(engine, replica="nobody").code() == 404
        engine.apply(DeploymentSpec("others", AgentTemplate(Worker), 1))
        wait_for(lambda: engine.workload("others").ready == 1)
        assert call(engine, replica="others").code() == 404
        key = engine.memory.get_agent("workers").current_attempt_key
        engine.capability_broker.agent_stopping("workers", key)
        assert call(engine, replica="workers").code() == 409
        assert STARTED == []


def test_exact_replica_that_stops_ends_the_wait():
    with workers(2) as engine:
        chosen = names(engine)[0]
        call(engine, key="a", replica=chosen)
        wait_for(lambda: STARTED == ["a"])
        waiting = call(engine, key="b", replica=chosen)
        key = engine.memory.get_agent(chosen).current_attempt_key
        engine.capability_broker.agent_stopping(chosen, key)
        assert waiting.code() == 409
        assert STARTED == ["a"]


def test_exact_replica_that_started_again_ends_the_wait(monkeypatch):
    with workers(1) as engine:
        call(engine, key="a", replica="workers")
        wait_for(lambda: STARTED == ["a"])
        waiting = call(engine, key="b", replica="workers")
        with monkeypatch.context() as patch:
            # It ends and starts again before anyone looks at the line.
            patch.setattr(engine.capability_broker, "advance_services", lambda: None)
            engine.scale("workers", 0)
            door("a").set()
            wait_for(lambda: engine.memory.get_agent("workers") is None)
            engine.scale("workers", 1)
            wait_for(lambda: engine.capability_broker.is_ready("workers"))
            assert waiting.outcomes == []
        assert waiting.code() == 409
        assert STARTED == ["a"]


def test_waiting_for_a_replica_does_not_stop_the_others():
    with workers(2) as engine:
        busy = names(engine)[0]
        call(engine, key="a", replica=busy)
        wait_for(lambda: STARTED == ["a"])
        for key in "bc":
            call(engine, key=key)
        wait_for(lambda: STARTED == ["a", "b"])
        chosen = call(engine, key="d", replica=busy)
        last = call(engine, key="e")
        door("b").set()
        wait_for(lambda: STARTED == ["a", "b", "c"])
        door("c").set()
        door("e").set()
        # "d" is before "e" in the line, and still waits for the busy one.
        assert last.one().result == "e"
        assert chosen.outcomes == []


def test_deadline_in_line_is_504_and_never_runs():
    with workers(1) as engine:
        call(engine, key="a")
        wait_for(lambda: STARTED == ["a"])
        late = call(engine, key="b", deadline=time.time() + 0.3)
        assert late.code() == 504
        assert late.one().replica is None
        door("a").set()
        time.sleep(0.2)
        assert STARTED == ["a"]
        assert len(late.outcomes) == 1


def test_deadline_during_the_run_is_504_once():
    with workers(1) as engine:
        slow = call(engine, key="a", deadline=time.time() + 0.4)
        assert slow.code() == 504
        assert slow.one().replica == "workers"
        door("a").set()
        time.sleep(0.2)
        assert len(slow.outcomes) == 1


def test_waited_call_has_its_whole_timeout():
    with workers(1) as engine:
        first = call(engine, "nap", args={"seconds": 1.2})
        second = call(engine, "nap", args={"seconds": 1.2})
        # Together they take longer than the timeout of one, which is two seconds.
        assert first.one().result == second.one().result == "rested"


def test_line_longer_than_the_capability_timeout_is_504():
    with workers(1) as engine:
        call(engine, key="a")
        wait_for(lambda: STARTED == ["a"])
        started = time.monotonic()
        waiting = call(engine, "nap", args={"seconds": 0.0})
        assert waiting.code() == 504
        assert 1.9 < time.monotonic() - started < 4.0
        assert STARTED == ["a"]


def test_limit_counts_by_owner():
    with workers(1, service_max_pending=2) as engine:
        for key in "ab":
            call(engine, key=key, owner=("cli", "reports"))
        assert call(engine, key="c", owner=("cli", "reports")).code() == 429
        other = call(engine, key="d", owner=("mcp_server", "reports"))
        assert other.outcomes == []
        for key in "abd":
            door(key).set()
        assert other.one().result == "d"


def test_close_answers_the_line():
    with workers(1) as engine:
        running = call(engine, key="a")
        wait_for(lambda: STARTED == ["a"])
        waiting = [call(engine, key=key) for key in "bc"]
        engine.capability_broker.close()
        assert [reply.code() for reply in (running, *waiting)] == [503] * 3
        assert call(engine, key="d").code() == 503
        assert STARTED == ["a"]


class Broken(Collected):
    """A reply that fails to hand the outcome over."""

    def send(self, outcome: Outcome) -> None:
        super().send(outcome)
        raise RuntimeError("nobody there")


def test_a_reply_that_fails_does_not_hold_the_line():
    with workers(1) as engine:
        call(engine, key="a")
        wait_for(lambda: STARTED == ["a"])
        broken = Broken()
        engine.capability_broker.submit(
            ServiceCall(
                "reports",
                "hold",
                {"key": "b"},
                False,
                broken,
                deadline=time.time() + 0.3,
            )
        )
        after = call(engine, key="c")
        door("c").set()
        wait_for(lambda: broken.outcomes)
        door("a").set()
        assert after.one().result == "c"
        time.sleep(0.2)
        assert STARTED == ["a", "c"]
        assert len(broken.outcomes) == len(after.outcomes) == 1


def test_a_blocked_caller_keeps_the_time_by_itself(monkeypatch):
    with workers(1) as engine:
        broker = engine.capability_broker
        monkeypatch.setattr(broker, "advance_services", lambda: None)
        started = time.monotonic()
        with pytest.raises(CapabilityError) as error:
            broker.invoke_service(
                "reports",
                "nap",
                {"seconds": 3.0},
                allow_side_effects=False,
                deadline=time.time() + 8,
            )
        assert error.value.code == 504
        # The timeout of the capability, not the deadline of the caller.
        assert time.monotonic() - started < 2.8


def test_the_outcome_tells_if_the_capability_has_side_effects():
    with workers(1) as engine:
        reply = Collected()
        engine.capability_broker.submit(
            ServiceCall("reports", "reset", {}, True, reply)
        )
        assert reply.one().side_effects is True
        assert call(engine, "nap", args={"seconds": 0.0}).one().side_effects is False


def test_a_call_that_expires_in_line_is_counted_once():
    with workers(1) as engine:
        caller = Caller("client", "cli")
        call(engine, key="a", caller=caller)
        wait_for(lambda: STARTED == ["a"])
        late = call(engine, key="b", caller=caller, deadline=time.time() + 0.2)
        assert late.code() == 504
        traffic = engine.capability_broker.traffic()
        assert [calls.count for calls in traffic.calls.values()] == [1]
        refused = traffic.refusals[caller, "reports"]
        assert (refused.count, refused.code) == (1, 504)
