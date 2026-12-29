"""What the history says of the calls to the Services, whoever makes them."""

import time

import pytest

from PyOrchestrate import DeploymentSpec, Orchestrator, ServiceSpec
from PyOrchestrate.core.agent import LoopingThreadAgent
from PyOrchestrate.core.capabilities import CapabilityError, ServiceError, capability
from PyOrchestrate.core.orchestrator.event_store import CAPABILITY_INVOKED
from PyOrchestrate.core.orchestrator.service_call import WaitingReply
from PyOrchestrate.core.utilities.validation import ConfigValidationError
from test.submitting import invoke
from test.test_agent_classes_command import refusal, running, send
from test.test_call_counting import (  # noqa: F401 - ready and scene are fixtures
    Fragile,
    Scene,
    code_of,
    connection,
    ready,
    scene,
)
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for


def recorded(engine: Orchestrator) -> list:
    return engine.event_bus.event_store.last(1000, event_name=CAPABILITY_INVOKED)


def only(engine: Orchestrator):
    """The one event there is, once it is there."""
    (event,) = wait_for(lambda: recorded(engine))
    return event


def test_a_call_of_an_agent(ready):  # noqa: F811
    ready.call().result(5)

    event = only(ready.engine)
    assert (event.category, event.agent, event.severity) == (
        "capability",
        "workers",
        "INFO",
    )
    assert float(event.data.pop("duration_ms")) >= 0
    # No arguments: they may be confidential.
    assert event.data == {
        "source": "agent",
        "caller": "consumer",
        "service": "reports",
        "capability": "identity",
        "outcome": "ok",
        "side_effects": "False",
    }


def test_an_expected_error_is_a_warning(ready):  # noqa: F811
    code_of(ready.call("refuse"))

    event = only(ready.engine)
    assert event.severity == "WARN"
    assert (event.data["outcome"], event.data["reason"], event.data["error"]) == (
        "422",
        "no_courier",
        "Nobody is free",
    )
    assert "s3cr3t" not in str(event)


def test_a_bug_is_an_error(ready):  # noqa: F811
    code_of(ready.call("explode"))

    event = only(ready.engine)
    assert (event.severity, event.data["outcome"]) == ("ERROR", "500")
    assert event.data["error"] == "RuntimeError: no"
    assert "reason" not in event.data


def test_a_refused_call_has_no_replica(ready):  # noqa: F811
    code_of(ready.call(service="archive"))

    event = only(ready.engine)
    assert (event.agent, event.severity) == (None, "ERROR")
    assert (event.data["outcome"], event.data["caller"]) == ("404", "consumer")
    assert "side_effects" not in event.data


def test_the_time_in_line_is_part_of_the_call(ready):  # noqa: F811
    held = ready.hold()
    waiting = ready.call()
    time.sleep(0.4)
    ready.release.set()
    held.result(5)
    waiting.result(5)

    by_name = {event.data["capability"]: event for event in recorded(ready.engine)}
    assert float(by_name["identity"].data["duration_ms"]) >= 300


def test_a_route_and_the_clients(ready):  # noqa: F811
    broker = ready.engine.capability_broker
    options = {"allow_side_effects": False, "deadline": time.time() + 5}
    broker.invoke_service("reports", "identity", {}, route="/reports", **options)
    broker.invoke_service("reports", "identity", {}, **options)

    told = [event.data for event in recorded(ready.engine)]
    assert [item["source"] for item in told] == ["gateway", "gateway"]
    assert [item.get("caller") for item in told] == ["/reports", None]
    assert all("args" not in item for item in told)


@pytest.mark.parametrize("stopped", ["caller", "replica", "caller in line"])
def test_a_call_interrupted_on_purpose(ready, stopped):  # noqa: F811
    held = ready.hold()
    if stopped == "caller in line":
        waiting = ready.call(timeout=10)
        wait_for(lambda: ready.engine.capability_broker._queued)
        ready.engine.scale("consumer", 0)
        assert code_of(waiting) == 503
    else:
        ready.engine.scale("consumer" if stopped == "caller" else "workers", 0)
        time.sleep(0.2)
    if stopped == "replica":
        # The call goes on, and ends well, while the replica waits for it.
        ready.release.set()
        assert held.result(5) == "held"
        assert only(ready.engine).data["outcome"] == "ok"
        return
    events = wait_for(lambda: recorded(ready.engine))
    assert {event.data["outcome"] for event in events} == {"interrupted"}
    assert {event.severity for event in events} == {"WARN"}


def test_a_replica_that_ends_by_itself(scene):  # noqa: F811
    scene.deploy_consumer()
    scene.engine.apply(DeploymentSpec("workers", Fragile, 1))
    wait_for(lambda: scene.engine.workload("workers").ready == 1)
    code_of(scene.call("crash", timeout=10))

    event = only(scene.engine)
    assert (event.severity, event.data["outcome"]) == ("ERROR", "502")


class Pretends(ServiceError):
    reason = "pretends"
    interrupted = True


class Pretender(LoopingThreadAgent):
    def cycle(self):
        super().cycle()
        time.sleep(0.01)

    @capability(description="Say that it was stopped, when it was not")
    def identity(self) -> str:
        raise Pretends("Stopped")


def test_an_expected_error_cannot_say_that_it_was_interrupted(scene):  # noqa: F811
    """Only the orchestrator knows it: the call would leave the counts."""
    scene.deploy_consumer()
    scene.engine.apply(DeploymentSpec("workers", Pretender, 1))
    wait_for(lambda: scene.engine.workload("workers").ready == 1)

    with pytest.raises(ServiceError, match="Stopped") as caught:
        scene.call().result(5)

    assert not caught.value.interrupted
    assert only(scene.engine).data["outcome"] == "422"
    assert scene.traffic.calls[connection()].expected.reason == "pretends"


@pytest.mark.parametrize("asked", [True, False])
def test_a_caller_that_ends(ready, asked):  # noqa: F811
    broker = ready.engine.capability_broker
    ready.hold()
    # The calls stay in line, and in progress, until the caller is gone.
    ready.call(timeout=10)
    wait_for(lambda: broker._queued)
    entry = ready.engine.memory.get_agent("consumer")
    key = entry.current_attempt_key
    if asked:
        broker.stop_requested("consumer", key)
    broker.agent_terminated("consumer", key)

    told = {(e.severity, e.data["outcome"]) for e in recorded(ready.engine)}
    assert told == {("WARN", "interrupted") if asked else ("ERROR", "503")}
    assert len(recorded(ready.engine)) == 2


def test_calls_out_of_time_are_recorded_once(ready):  # noqa: F811
    running = ready.hold(timeout=1)
    in_line = ready.call(timeout=0.5)
    assert (code_of(in_line), code_of(running)) == (504, 504)
    wait_for(lambda: len(recorded(ready.engine)) == 2)
    # The late answer adds nothing.
    ready.release.set()
    ready.call().result(5)

    told = [(e.agent, e.data["outcome"]) for e in recorded(ready.engine)]
    assert told == [(None, "504"), ("workers", "504"), ("workers", "ok")]


def test_the_end_of_the_orchestrator_interrupts_the_calls(ready):  # noqa: F811
    ready.hold()
    ready.call(timeout=10)
    wait_for(lambda: ready.engine.capability_broker._queued)
    ready.engine.capability_broker.close()

    told = [(e.severity, e.data["outcome"]) for e in recorded(ready.engine)]
    assert told == [("WARN", "interrupted")] * 2


def test_a_chain_has_an_event_for_each_call(ready):  # noqa: F811
    ready.deploy_middle("second", "reports")
    ready.release.set()
    ready.call("hold", service="second").result(5)

    told = [(e.data["caller"], e.data["service"]) for e in recorded(ready.engine)]
    assert told == [("second", "reports"), ("consumer", "second")]


def deployed(engine: Orchestrator) -> Scene:
    scene = Scene(engine)  # noqa: F811
    engine.apply_service(ServiceSpec("reports", "workers"))
    scene.deploy_consumer()
    scene.deploy_workers()
    return scene


def test_the_calls_push_out_only_other_calls():
    with running_engine(history_max_calls=3, history_max_events=1000) as engine:
        scene = deployed(engine)  # noqa: F811
        store = engine.event_bus.event_store
        # A replica is ready a moment before its event is there.
        for name in ("consumer", "workers"):
            wait_for(lambda: store.last(1, agent=name, event_name="agent_ready"))
        before = store.last(1000)
        for _ in range(5):
            scene.call().result(5)

        assert len(recorded(engine)) == 3
        assert store.last(1000, calls=False) == before
        # In order of time, whatever the ring they are in.
        everything = [event.seq for event in store.last(1000)]
        assert everything == sorted(everything)
        assert len(everything) == len(before) + 3


def test_with_no_room_nothing_is_recorded():
    with running_engine(history_max_calls=0) as engine:
        deployed(engine).call().result(5)

        assert recorded(engine) == []
        assert CAPABILITY_INVOKED not in engine.event_bus.event_store.stats()["by_type"]


def test_the_setting_is_checked():
    with pytest.raises(ConfigValidationError, match="history_max_calls"):
        Orchestrator(Orchestrator.Config(history_max_calls=-1))


def test_a_call_that_cannot_be_recorded_is_answered(ready, monkeypatch):  # noqa: F811
    def broken(**event):
        raise RuntimeError("no room")

    monkeypatch.setattr(ready.engine.event_bus.event_store, "record", broken)
    assert ready.call().result(5) == "workers"


def test_the_command_can_leave_the_calls_out():
    with running() as engine:
        with pytest.raises(CapabilityError):
            invoke(engine, "nowhere", "save", client="cli")

        def names(**params):
            found = send(engine, "history", [params])["events"]
            return {event["event_name"] for event in found}

        assert CAPABILITY_INVOKED in names()
        assert CAPABILITY_INVOKED not in names(calls=False)
        assert names(event_name=CAPABILITY_INVOKED) == {CAPABILITY_INVOKED}
        assert names(event_name=CAPABILITY_INVOKED, calls=False) == set()
        wrong = refusal(lambda: send(engine, "history", [{"calls": "no"}]))
        assert wrong.code == 400


@pytest.mark.parametrize(
    "sender, source",
    [
        ("cli", "cli"),
        ("mcp_server", "mcp"),
        ("web_interface", "console"),
        ("x", "other"),
    ],
)
def test_a_client_tells_where_it_calls_from_and_with_what(sender, source):
    with running() as engine:
        assert engine.command_interface is not None
        reply = WaitingReply()
        call = engine.command_interface.command_handler.service_call(
            ["nowhere", "save", {"value": 1}],
            sender=sender,
            received_at=time.time(),
            reply=reply,
        )
        engine.capability_broker.submit(call)

        data = only(engine).data
        assert (data["source"], data["args"]) == (source, '{"value": 1}')
        assert "caller" not in data
