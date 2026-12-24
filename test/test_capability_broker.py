"""The orchestrator side of capabilities: `CapabilityBroker` and its wiring."""

import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec
from PyOrchestrate.core.agent import LoopingProcessAgent, LoopingThreadAgent
from PyOrchestrate.core.capabilities import CapabilityError, capability
from PyOrchestrate.core.orchestrator.memory import AgentLifecycleState
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.event import AgentEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from PyOrchestrate.core.utilities.validation import ConfigValidationError


class Sensors(LoopingThreadAgent):
    calls = 0

    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Current readings by zone.")
    def current(self) -> dict[str, float]:
        type(self).calls += 1
        return {"A": 41.0, "B": 18.0}


class Slow(LoopingThreadAgent):
    started = threading.Event()
    finished = threading.Event()

    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Sleep, then answer.", timeout=10.0)
    def wait(self, seconds: float) -> str:
        type(self).started.set()
        time.sleep(seconds)
        type(self).finished.set()
        return "done"

    @capability(description="Sleep under a short timeout.", timeout=0.5)
    def nap(self, seconds: float) -> str:
        time.sleep(seconds)
        return "rested"

    @capability(description="The generation serving the call.")
    def generation(self) -> int:
        return self.generation_id

    @capability(description="Fail on purpose.")
    def explode(self) -> str:
        raise ValueError("boom")


class Valve(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Open the valve of a zone.", side_effects=True)
    def open(self, zone: str) -> str:
        return f"open {zone}"


class Proc(LoopingProcessAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Echo a value.", timeout=10.0)
    def echo(self, value: str) -> str:
        return value

    @capability(description="Exit the process abruptly.", timeout=10.0)
    def die(self, after: float) -> str:
        time.sleep(after)
        os._exit(1)


def wait_for(condition: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.02)


@contextmanager
def running(agents: dict[str, type], **config: Any) -> Iterator[Orchestrator]:
    """A DAEMON orchestrator whose `join()` runs in a thread, agents ready."""
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=False,
            check_interval=0.1,
            **config,
        ),
        name="broker_orchestrator",
    )
    orchestrator.start()
    for name, agent_class in agents.items():
        orchestrator.apply(DeploymentSpec(name, AgentTemplate(agent_class), 1))
    joiner = threading.Thread(target=orchestrator.join, daemon=True)
    joiner.start()
    try:
        for name in agents:
            wait_for(lambda: orchestrator.capability_broker.is_ready(name))
        yield orchestrator
    finally:
        orchestrator.shutdown()
        joiner.join(timeout=10)


class Call:
    """An `invoke` running in a daemon thread, with its outcome kept."""

    def __init__(self, orchestrator: Orchestrator, *args: Any, **kwargs: Any):
        self.result: Any = None
        self.error: CapabilityError | None = None
        kwargs.setdefault("allow_side_effects", False)
        self._thread = threading.Thread(
            target=self._run,
            args=(orchestrator, args, kwargs),
            daemon=True,
        )
        self._thread.start()

    def _run(self, orchestrator: Orchestrator, args: tuple, kwargs: dict) -> None:
        try:
            self.result = orchestrator.capability_broker.invoke(*args, **kwargs)
        except CapabilityError as error:
            self.error = error

    def join(self, timeout: float = 15.0) -> "Call":
        self._thread.join(timeout)
        assert not self._thread.is_alive(), "the call did not return"
        return self


def pending(orchestrator: Orchestrator) -> int:
    return len(orchestrator.capability_broker._pending)


def code_of(call: Callable[[], Any]) -> int:
    with pytest.raises(CapabilityError) as caught:
        call()
    return caught.value.code


@pytest.fixture(autouse=True)
def reset_agents():
    Sensors.calls = 0
    Slow.started.clear()
    Slow.finished.clear()


@pytest.fixture
def orch():
    with running({"sensors": Sensors, "slow": Slow, "valve": Valve}) as result:
        yield result


@pytest.fixture
def proc_orch():
    with running({"proc": Proc}) as result:
        yield result


def test_invoke_returns_the_result(orch):
    result = orch.capability_broker.invoke(
        "sensors", "current", {}, allow_side_effects=False
    )

    assert result == {"A": 41.0, "B": 18.0}


@pytest.mark.parametrize(
    "call, code",
    [
        (("ghost", "current", {}), 404),
        (("sensors", "nope", {}), 404),
        (("sensors", "current", {"x": 1}), 400),
        (("valve", "open", {"zone": "B"}), 403),
    ],
)
def test_rejections_before_the_queue(orch, call, code):
    broker = orch.capability_broker

    assert code_of(lambda: broker.invoke(*call, allow_side_effects=False)) == code


def test_invalid_arguments_never_reach_the_agent(orch):
    broker = orch.capability_broker

    code = code_of(
        lambda: broker.invoke("sensors", "current", {"x": 1}, allow_side_effects=False)
    )
    time.sleep(0.3)

    assert code == 400
    assert Sensors.calls == 0


def test_side_effects_allowed_with_permission(orch):
    result = orch.capability_broker.invoke(
        "valve", "open", {"zone": "B"}, allow_side_effects=True
    )

    assert result == "open B"


def test_method_exception_is_500_with_type_and_message(orch):
    with pytest.raises(CapabilityError) as caught:
        orch.capability_broker.invoke("slow", "explode", {}, allow_side_effects=False)

    assert caught.value.code == 500
    assert str(caught.value) == "ValueError: boom"


def test_stopped_agent_is_409_then_works_after_start(orch):
    broker = orch.capability_broker
    orch.scale("sensors", 0)
    wait_for(lambda: not orch.workload("sensors").active)

    code = code_of(
        lambda: broker.invoke("sensors", "current", {}, allow_side_effects=False)
    )
    assert code == 409
    assert broker.is_ready("sensors") is False

    wait_for(lambda: orch.workload("sensors").stopping == 0)
    orch.scale("sensors", 1)
    wait_for(lambda: broker.is_ready("sensors"))

    result = broker.invoke("sensors", "current", {}, allow_side_effects=False)
    assert result == {"A": 41.0, "B": 18.0}


def test_slow_call_is_504_and_late_answer_does_not_leak(orch):
    broker = orch.capability_broker
    started = time.monotonic()

    with pytest.raises(CapabilityError) as error:
        broker.invoke(
            "slow", "wait", {"seconds": 2.0}, allow_side_effects=False, timeout=0.5
        )
    elapsed = time.monotonic() - started

    assert error.value.code == 504
    assert str(error.value) == "Capability 'wait' of 'slow' timed out after 0.5 s"
    assert elapsed < 1.5
    # Queued behind the late call: a leaked late answer would be "done".
    generation = broker.invoke("slow", "generation", {}, allow_side_effects=False)
    assert generation == orch.memory.get_agent("slow").generation_id
    assert Slow.finished.is_set()
    assert broker.invoke("slow", "wait", {"seconds": 0.0}, allow_side_effects=False)
    assert pending(orch) == 0


def test_timeout_above_the_capability_timeout_is_capped(orch):
    broker = orch.capability_broker
    started = time.monotonic()

    code = code_of(
        lambda: broker.invoke(
            "slow", "nap", {"seconds": 2.0}, allow_side_effects=False, timeout=60.0
        )
    )

    assert code == 504
    assert time.monotonic() - started < 1.5


def test_call_past_its_deadline_on_arrival_is_504_and_never_sent(orch):
    broker = orch.capability_broker
    started = time.monotonic()

    code = code_of(
        lambda: broker.invoke(
            "slow",
            "wait",
            {"seconds": 0.0},
            allow_side_effects=False,
            timeout=1.0,
            started_at=time.time() - 2.0,
        )
    )

    assert code == 504
    assert time.monotonic() - started < 0.2
    assert pending(orch) == 0
    # Nothing was queued: a later call is served at once and the method of
    # the expired one never ran.
    assert broker.invoke("slow", "generation", {}, allow_side_effects=False)
    assert not Slow.started.is_set()
    events = orch.event_bus.event_store.last(
        n=10, agent="slow", event_name="CAPABILITY_INVOKED"
    )
    assert [event.data["outcome"] for event in events] == ["504", "ok"]


def test_deadline_counts_from_started_at(orch):
    broker = orch.capability_broker
    started = time.monotonic()

    code = code_of(
        lambda: broker.invoke(
            "slow",
            "wait",
            {"seconds": 2.0},
            allow_side_effects=False,
            timeout=1.0,
            started_at=time.time() - 0.7,
        )
    )

    assert code == 504
    # 0.3 s left of the 1 s budget, not a full second from now.
    assert time.monotonic() - started < 0.8


def test_pending_cap_answers_429():
    with running({"slow": Slow}, capability_max_pending=2) as orchestrator:
        first = Call(orchestrator, "slow", "wait", {"seconds": 1.0})
        second = Call(orchestrator, "slow", "wait", {"seconds": 1.0})
        wait_for(lambda: pending(orchestrator) == 2)

        code = code_of(
            lambda: orchestrator.capability_broker.invoke(
                "slow", "wait", {"seconds": 0.0}, allow_side_effects=False
            )
        )

        assert code == 429
        assert first.join().result == "done"
        assert second.join().result == "done"


def test_agent_dying_during_a_call_is_502_before_timeout(proc_orch):
    started = time.monotonic()

    code = code_of(
        lambda: proc_orch.capability_broker.invoke(
            "proc", "die", {"after": 0.0}, allow_side_effects=False
        )
    )

    assert code == 502
    assert time.monotonic() - started < 5.0


def test_process_agent_capability(proc_orch):
    result = proc_orch.capability_broker.invoke(
        "proc", "echo", {"value": "x"}, allow_side_effects=False
    )

    assert result == "x"


def test_restart_drops_old_answers_and_fails_queued_calls(orch):
    broker = orch.capability_broker
    old_key = orch.memory.get_agent("slow").current_attempt_key
    late = Call(orch, "slow", "wait", {"seconds": 2.0}, timeout=0.5)
    wait_for(Slow.started.is_set)
    queued = Call(orch, "slow", "generation", {})
    assert late.join().error.code == 504

    orch.scale("slow", 0)

    assert queued.join().error.code == 502
    wait_for(lambda: not orch.workload("slow").active)
    wait_for(lambda: orch.workload("slow").stopping == 0)
    orch.scale("slow", 1)
    wait_for(lambda: broker.is_ready("slow"))
    # The old generation's call is still running; its answer comes later.
    wait_for(Slow.finished.is_set)
    time.sleep(0.3)

    generation = broker.invoke("slow", "generation", {}, allow_side_effects=False)

    assert generation == 1
    assert orch.memory.get_agent("slow").current_attempt_key != old_key
    assert pending(orch) == 0


def test_process_dead_with_queued_requests_restarts_and_shuts_down(proc_orch):
    broker = proc_orch.capability_broker
    calls = [Call(proc_orch, "proc", "die", {"after": 2.0})]
    wait_for(lambda: pending(proc_orch) == 1)
    # Let the agent pick `die` up, so the next two stay queued behind it.
    time.sleep(0.5)
    calls += [Call(proc_orch, "proc", "echo", {"value": str(i)}) for i in range(2)]
    wait_for(lambda: pending(proc_orch) == 3)

    assert [call.join().error.code for call in calls] == [502, 502, 502]

    wait_for(lambda: not proc_orch.workload("proc").active)
    wait_for(lambda: broker.is_ready("proc"))
    assert broker.invoke("proc", "echo", {"value": "y"}, allow_side_effects=False)
    channel = proc_orch.memory.get_agent("proc").capability_channel

    started = time.monotonic()
    proc_orch.shutdown()

    assert time.monotonic() - started < 10.0
    assert channel is not None and channel._closed


def test_stop_during_a_call_longer_than_agent_stop_timeout():
    # A single-agent stop only requests the stop: agent_stop_timeout bounds
    # the orchestrator shutdown, not this path. The agent waits for its call.
    with running({"slow": Slow}, agent_stop_timeout=1.0) as orchestrator:
        call = Call(orchestrator, "slow", "wait", {"seconds": 3.0})
        wait_for(Slow.started.is_set)

        orchestrator.scale("slow", 0)

        assert call.join().result == "done"
        wait_for(lambda: orchestrator.workload("slow").stopping == 0)
        assert orchestrator.memory.get_agent("slow") is None


def test_shutdown_during_a_call_longer_than_agent_stop_timeout():
    with running({"slow": Slow}, agent_stop_timeout=1.0) as orchestrator:
        call = Call(orchestrator, "slow", "wait", {"seconds": 3.0})
        wait_for(Slow.started.is_set)
        started = time.monotonic()

        orchestrator.shutdown()

        assert time.monotonic() - started < 2.5
        assert call.join().error.code == 503
        entry = orchestrator.memory.get_agent("slow")
        assert entry.state is AgentLifecycleState.QUARANTINED
        # The agent still lets the call finish, after the caller got 503.
        assert Slow.finished.wait(5.0)
        code = code_of(
            lambda: orchestrator.capability_broker.invoke(
                "slow", "generation", {}, allow_side_effects=False
            )
        )
        assert code == 503


def test_every_invoke_is_in_history(orch):
    broker = orch.capability_broker
    broker.invoke("sensors", "current", {}, allow_side_effects=False)
    code_of(
        lambda: broker.invoke("sensors", "current", {"x": 1}, allow_side_effects=False)
    )

    events = orch.event_bus.event_store.last(
        n=10, agent="sensors", event_name="CAPABILITY_INVOKED"
    )

    assert [event.data["outcome"] for event in events] == ["ok", "400"]
    assert [event.severity for event in events] == ["INFO", "ERROR"]
    first = events[0]
    assert first.category == "capability"
    assert first.data["capability"] == "current"
    assert first.data["side_effects"] == "False"
    assert float(first.data["duration_ms"]) >= 0
    assert events[1].data["args"] == '{"x": 1}'


def test_capability_result_is_not_an_unknown_event(orch):
    warnings: list[str] = []
    sink = orch.logger.add(lambda message: warnings.append(str(message)))
    try:
        orch.capability_broker.invoke(
            "sensors", "current", {}, allow_side_effects=False
        )
    finally:
        orch.logger.remove(sink)

    assert not [line for line in warnings if "Unknown agent event" in line]


@pytest.mark.parametrize(
    "field",
    ["capability_max_pending", "service_max_pending", "command_invoke_workers"],
)
def test_config_rejects_non_positive_capability_limits(field):
    with pytest.raises(ConfigValidationError):
        Orchestrator(
            config=Orchestrator.Config(
                run_mode=RunMode.DAEMON, enable_command_interface=False, **{field: 0}
            )
        )


def test_logical_close_withdraws_readiness_and_preserves_pending_reply():
    entered, release = threading.Event(), threading.Event()

    class HeldSensor(Sensors):
        @capability(description="Wait until the test releases this request.")
        def held(self) -> str:
            entered.set()
            assert release.wait(5)
            return "finished"

    with running({"sensor": HeldSensor}) as orchestrator:
        broker = orchestrator.capability_broker
        entry = orchestrator.memory.get_agent("sensor")
        call = Call(orchestrator, "sensor", "held", {})
        try:
            assert entered.wait(1)
            for event in (AgentEvent.AGENT_CLOSE, AgentEvent.AGENT_READY):
                message = ServiceMessage.create_status(
                    sender="sensor", status="success", event_name=event.value
                )
                message.payload["attempt_key"] = entry.current_attempt_key
                orchestrator.message_router.route_agent_message(message)

            assert entry.is_alive()
            assert not broker.is_ready("sensor")
            assert (
                code_of(
                    lambda: broker.invoke(
                        "sensor", "current", {}, allow_side_effects=False
                    )
                )
                == 409
            )
        finally:
            release.set()
        assert call.join().result == "finished"
