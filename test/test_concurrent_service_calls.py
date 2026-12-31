"""Several `call_service` calls in progress at once from one agent."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import signal
import threading
import time
from uuid import uuid4

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, ServiceSpec
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind
from PyOrchestrate.core.capabilities import CapabilityError, capability
from PyOrchestrate.core.capabilities.errors import AgentStoppingError
from PyOrchestrate.core.capabilities.service import ServiceClient
from PyOrchestrate.core.utilities.agent_line import AgentHub
from PyOrchestrate.core.utilities.event import OrchestratorEvent
from test.submitting import invoke
from test.test_internal_service import deploy, running_engine
from test.test_workload_lifecycle import wait_for

# Agents and tests meet through files, so that the same test covers threads and
# processes. The agents are at module level because a process agent is pickled.


def wait_until(condition, timeout):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            raise TimeoutError("condition did not become true")
        time.sleep(0.01)


def write_json(path, value):
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(value))
    partial.rename(path)


class Holding:
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(60)

    @capability(description="Return once enough replicas are here", timeout=30)
    def meet(self, expected: int) -> str:
        folder = self.config.folder
        (folder / f"{self.name}.in").touch()
        wait_until(lambda: len(list(folder.glob("*.in"))) >= expected, 10)
        return self.name

    @capability(description="Return the key once it is released", timeout=30)
    def hold(self, key: str) -> str:
        folder = self.config.folder
        (folder / f"{key}.started").touch()
        gates = (folder / f"{key}.release", folder / "all.release")
        wait_until(lambda: any(gate.exists() for gate in gates), 25)
        return key


class ThreadWorker(Holding, BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        folder: Path

    config: Config


class ProcessWorker(Holding, BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        folder: Path

    config: Config


class SelfCallingWorker(ThreadWorker):
    @capability(description="Call the Service of this replica", timeout=10)
    def loop(self) -> int:
        return outcome_of(
            lambda: self.call_service("reports", "hold", {"key": "inner"}, timeout=0.5)
        )


class MeetingCaller:
    def execute(self):
        super().execute()
        with ThreadPoolExecutor(3) as pool:
            calls = [
                pool.submit(
                    self.call_service, "reports", "meet", {"expected": 3}, timeout=15
                )
                for _ in range(3)
            ]
            names = [call.result() for call in calls]
        write_json(self.config.folder / "outcome", sorted(names))


class MeetingThreadCaller(MeetingCaller, BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        folder: Path

    config: Config


class MeetingProcessCaller(MeetingCaller, BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        folder: Path

    config: Config


def outcome_of(call):
    try:
        return call()
    except CapabilityError as error:
        return error.code


class HoldingCaller:
    """Make three held calls and record how each one ends."""

    def execute(self):
        super().execute()

        def held(key):
            return outcome_of(
                lambda: self.call_service("reports", "hold", {"key": key}, timeout=20)
            )

        with ThreadPoolExecutor(3) as pool:
            outcomes = list(pool.map(held, "abc"))
        write_json(self.config.folder / "outcome", outcomes)


class HoldingThreadCaller(HoldingCaller, BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        folder: Path

    config: Config


class HoldingProcessCaller(HoldingCaller, BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        folder: Path

    config: Config


class LateCaller(BaseThreadAgent):
    """Call a Service only after the stop request."""

    class Config(BaseThreadAgent.Config):
        folder: Path

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(60)
        outcome = outcome_of(
            lambda: self.call_service("reports", "hold", {"key": "late"})
        )
        write_json(self.config.folder / "outcome", outcome)


class UncaughtCaller(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.call_service("reports", "hold", {"key": "a"}, timeout=20)


class SlowToStopCaller(UncaughtCaller):
    def on_stop(self):
        time.sleep(0.3)  # The event of the stop is set after it.


class ClosingCaller(BaseThreadAgent):
    """Call a Service from `on_close`, after a natural end or a stop."""

    class Config(BaseThreadAgent.Config):
        folder: Path
        until_stopped: bool = False

    config: Config

    def execute(self):
        super().execute()
        if self.config.until_stopped:
            self.control_events.stop_event.wait(60)

    def on_close(self):
        outcome = outcome_of(
            lambda: self.call_service("reports", "meet", {"expected": 1})
        )
        write_json(self.config.folder / "outcome", outcome)


class FarewellCaller(BaseThreadAgent):
    """Call a Service from `on_stop`, which runs before the stop is signalled."""

    class Config(BaseThreadAgent.Config):
        folder: Path

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(60)

    def on_stop(self):
        super().on_stop()
        outcome = outcome_of(
            lambda: self.call_service("reports", "hold", {"key": "late"}, timeout=20)
        )
        write_json(self.config.folder / "outcome", outcome)


class Caller(BaseThreadAgent):
    """An idle agent: the tests use its `call_service` from their own threads."""

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(60)

    @capability(description="Hold through the Service", timeout=30)
    def relay(self, key: str) -> str:
        return self.call_service("reports", "hold", {"key": key}, timeout=15)


@contextmanager
def reports_service(folder, worker=ThreadWorker, replicas=2, **config):
    with running_engine(max_workers=8, **config) as engine:
        engine.apply_service(ServiceSpec("reports", "workers"))
        template = AgentTemplate(worker, worker.Config(folder=folder))
        engine.apply(DeploymentSpec("workers", template, replicas))
        wait_for(lambda: engine.workload("workers").ready == replicas)
        try:
            yield engine
        finally:
            (folder / "all.release").touch()


@pytest.fixture
def pool():
    with ThreadPoolExecutor(4) as executor:
        yield executor


def start_caller(engine):
    engine.apply_service(ServiceSpec("caller", "caller"))
    deploy(engine, "caller", Caller)
    return engine.memory.get_agent("caller").instance


def deploy_template(engine, template):
    engine.apply(DeploymentSpec("caller", template, 1))
    wait_for(lambda: engine.capability_broker.is_ready("caller"))


def hold(pool, caller, folder, key, timeout=15):
    """Start a held call and return its future once a replica is running it."""
    call = pool.submit(
        caller.call_service, "reports", "hold", {"key": key}, timeout=timeout
    )
    wait_until(lambda: (folder / f"{key}.started").exists() or call.done(), 5)
    assert not call.done(), call.exception()
    return call


def wait_in_line(pool, engine, caller, key, timeout=15):
    """Start a call that finds every replica busy and return its future."""
    before = len(engine.capability_broker._queued)
    call = pool.submit(
        caller.call_service, "reports", "hold", {"key": key}, timeout=timeout
    )
    wait_until(lambda: len(engine.capability_broker._queued) > before or call.done(), 5)
    assert not call.done(), call.exception()
    return call


def release(folder, key):
    (folder / f"{key}.release").touch()


def read_outcome(folder, timeout):
    path = folder / "outcome"
    wait_until(path.exists, timeout)
    return json.loads(path.read_text())


@pytest.mark.parametrize(
    "caller, worker",
    [(MeetingThreadCaller, ThreadWorker), (MeetingProcessCaller, ProcessWorker)],
    ids=["thread", "process"],
)
def test_one_agent_keeps_several_replicas_busy(tmp_path, caller, worker):
    with reports_service(tmp_path, worker, replicas=3) as engine:
        template = AgentTemplate(caller, caller.Config(folder=tmp_path))
        engine.apply(JobSpec("caller", template))
        wait_until(lambda: engine.workload("caller").result is not None, 20)
        assert engine.workload("caller").result is OutcomeKind.SUCCEEDED
    names = json.loads((tmp_path / "outcome").read_text())
    assert len(set(names)) == 3


def test_replies_in_reverse_order_reach_their_callers(tmp_path, pool):
    with reports_service(tmp_path) as engine:
        caller = start_caller(engine)
        first = hold(pool, caller, tmp_path, "a")
        second = hold(pool, caller, tmp_path, "b")
        release(tmp_path, "b")
        assert second.result(5) == "b"
        assert not first.done()
        release(tmp_path, "a")
        assert first.result(5) == "a"


def test_late_reply_does_not_affect_other_calls(tmp_path, pool):
    with reports_service(tmp_path) as engine:
        caller = start_caller(engine)
        late = hold(pool, caller, tmp_path, "a", timeout=0.5)
        other = hold(pool, caller, tmp_path, "b")
        with pytest.raises(CapabilityError) as error:
            late.result(5)
        assert error.value.code == 504
        release(tmp_path, "a")
        wait_for(lambda: len(engine.capability_broker._executing) == 1)
        release(tmp_path, "b")
        assert other.result(5) == "b"


def test_caller_over_the_limit_is_refused(tmp_path, pool):
    with reports_service(tmp_path, replicas=3, service_max_pending=2) as engine:
        caller = start_caller(engine)
        first = hold(pool, caller, tmp_path, "a")
        hold(pool, caller, tmp_path, "b")
        with pytest.raises(CapabilityError) as error:
            caller.call_service("reports", "hold", {"key": "c"})
        assert error.value.code == 429
        assert "already has 2 Service calls pending" in str(error.value)
        release(tmp_path, "a")
        assert first.result(5) == "a"
        hold(pool, caller, tmp_path, "d")


def test_agents_wait_their_turn_for_one_replica(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        engine.apply(DeploymentSpec("caller", AgentTemplate(Caller), 3))
        wait_for(lambda: engine.workload("caller").ready == 3)
        callers = [
            entry.instance
            for entry in engine.memory.agents
            if entry.workload_name == "caller"
        ]
        first = hold(pool, callers[0], tmp_path, "a")
        second = wait_in_line(pool, engine, callers[1], "b")
        third = wait_in_line(pool, engine, callers[2], "c")
        release(tmp_path, "a")
        assert first.result(5) == "a"
        wait_until((tmp_path / "b.started").exists, 5)
        assert not (tmp_path / "c.started").exists()
        release(tmp_path, "b")
        assert second.result(5) == "b"
        release(tmp_path, "c")
        assert third.result(5) == "c"


@pytest.mark.parametrize(
    "caller, worker",
    [(HoldingThreadCaller, ThreadWorker), (HoldingProcessCaller, ProcessWorker)],
    ids=["thread", "process"],
)
def test_one_replica_serves_every_waiting_call(tmp_path, caller, worker):
    with reports_service(tmp_path, worker, replicas=1) as engine:
        template = AgentTemplate(caller, caller.Config(folder=tmp_path))
        engine.apply(JobSpec("caller", template))
        wait_until(lambda: len(engine.capability_broker._queued) == 2, 10)
        release(tmp_path, "all")
        assert read_outcome(tmp_path, timeout=10) == ["a", "b", "c"]


def test_call_that_times_out_in_line_never_starts(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        caller = start_caller(engine)
        first = hold(pool, caller, tmp_path, "a")
        late = wait_in_line(pool, engine, caller, "b", timeout=0.5)
        assert outcome_of(lambda: late.result(5)) == 504
        wait_until(lambda: not engine.capability_broker._queued, 5)
        release(tmp_path, "a")
        assert first.result(5) == "a"
        assert caller.call_service("reports", "meet", {"expected": 1})
        assert not (tmp_path / "b.started").exists()


def test_waiting_calls_count_for_the_limit_of_the_caller(tmp_path, pool):
    with reports_service(tmp_path, replicas=1, service_max_pending=2) as engine:
        caller = start_caller(engine)
        hold(pool, caller, tmp_path, "a")
        wait_in_line(pool, engine, caller, "b")
        with pytest.raises(CapabilityError) as error:
            caller.call_service("reports", "hold", {"key": "c"})
        assert error.value.code == 429
        assert "already has 2 Service calls pending" in str(error.value)


def test_new_replica_takes_a_waiting_call(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        caller = start_caller(engine)
        hold(pool, caller, tmp_path, "a")
        waiting = wait_in_line(pool, engine, caller, "b")
        engine.scale("workers", 2)
        wait_until((tmp_path / "b.started").exists, 10)
        release(tmp_path, "b")
        assert waiting.result(5) == "b"


def test_waiting_call_is_served_by_a_replaced_replica(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        caller = start_caller(engine)
        hold(pool, caller, tmp_path, "a")
        waiting = wait_in_line(pool, engine, caller, "b")
        engine.scale("workers", 0)
        release(tmp_path, "a")
        wait_until(lambda: engine.memory.get_agent("workers") is None, 10)
        assert not waiting.done()
        engine.scale("workers", 1)
        wait_until((tmp_path / "b.started").exists, 10)
        release(tmp_path, "b")
        assert waiting.result(5) == "b"


def test_removed_service_ends_a_waiting_call(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        caller = start_caller(engine)
        hold(pool, caller, tmp_path, "a")
        waiting = wait_in_line(pool, engine, caller, "b")
        engine.remove_service("reports")
        assert outcome_of(lambda: waiting.result(3)) == 404


def test_stopped_caller_leaves_the_line(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        deploy(engine, "other", Caller)
        other = engine.memory.get_agent("other").instance
        first = hold(pool, other, tmp_path, "a")
        waiting = wait_in_line(pool, engine, start_caller(engine), "b")
        engine.scale("caller", 0)
        assert outcome_of(lambda: waiting.result(3)) == 503
        wait_until(lambda: not engine.capability_broker._queued, 3)
        release(tmp_path, "a")
        assert first.result(5) == "a"
        assert other.call_service("reports", "meet", {"expected": 1})
        assert not (tmp_path / "b.started").exists()


def test_call_from_on_stop_does_not_wait_in_line(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        hold(pool, start_caller(engine), tmp_path, "a")
        config = FarewellCaller.Config(folder=tmp_path)
        template = AgentTemplate(FarewellCaller, config)
        engine.apply(DeploymentSpec("leaving", template, 1))
        wait_for(lambda: engine.capability_broker.is_ready("leaving"))
        engine.scale("leaving", 0)
        assert read_outcome(tmp_path, timeout=3) == 503
        wait_until(lambda: engine.memory.get_agent("leaving") is None, 5)


def test_killed_caller_leaves_the_line(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        hold(pool, start_caller(engine), tmp_path, "held")
        config = HoldingProcessCaller.Config(folder=tmp_path)
        engine.apply(JobSpec("killed", AgentTemplate(HoldingProcessCaller, config)))
        wait_until(lambda: len(engine.capability_broker._queued) == 3, 10)
        engine.memory.get_agent("killed").instance.kill()
        wait_until(lambda: not engine.capability_broker._queued, 10)
        assert not (tmp_path / "a.started").exists()


def test_shutdown_ends_a_waiting_call(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        caller = start_caller(engine)
        hold(pool, caller, tmp_path, "a")
        waiting = wait_in_line(pool, engine, caller, "b")
        threading.Timer(0.5, release, (tmp_path, "a")).start()
        started = time.monotonic()
        engine.shutdown()
        assert time.monotonic() - started < 10
        assert outcome_of(lambda: waiting.result(1)) == 503
        assert engine.capability_broker._queued == []


def break_line_of(engine, name, patch):
    """Make the messages for an agent fail, and only those."""
    broken = engine.memory.get_agent(name).current_attempt_key
    tell = engine.msg_channel.tell

    def fail_for_one(key, msg):
        if key == broken:
            raise OSError("broken line")
        tell(key, msg)

    patch.setattr(engine.msg_channel, "tell", fail_for_one)


def test_failed_send_ends_the_call_and_frees_the_replica(tmp_path, monkeypatch):
    with reports_service(tmp_path, replicas=1) as engine:
        caller = start_caller(engine)

        def call():
            return caller.call_service("reports", "meet", {"expected": 1}, timeout=2)

        with monkeypatch.context() as patch:
            break_line_of(engine, "workers", patch)
            assert outcome_of(call) == 502
        assert call() == "workers"


def test_failed_reply_does_not_hold_the_line(tmp_path, pool, monkeypatch):
    with reports_service(tmp_path, replicas=1) as engine:
        deploy(engine, "other", Caller)
        other = engine.memory.get_agent("other").instance
        caller = start_caller(engine)
        hold(pool, caller, tmp_path, "a")
        wait_in_line(pool, engine, caller, "b")
        waiting = wait_in_line(pool, engine, other, "c")
        with monkeypatch.context() as patch:
            break_line_of(engine, "caller", patch)
            engine.remove_service("reports")
            assert outcome_of(lambda: waiting.result(3)) == 404


def test_replica_calling_its_own_service_times_out(tmp_path):
    with reports_service(tmp_path, SelfCallingWorker, replicas=1) as engine:
        caller = start_caller(engine)
        assert caller.call_service("reports", "loop", {}) == 504
        assert not (tmp_path / "inner.started").exists()


def test_adapter_call_neither_waits_nor_overtakes(tmp_path, pool):
    with reports_service(tmp_path, replicas=1) as engine:
        caller = start_caller(engine)
        hold(pool, caller, tmp_path, "a")
        waiting = wait_in_line(pool, engine, caller, "b")
        with pytest.raises(CapabilityError) as error:
            engine.capability_broker.invoke_service(
                "reports",
                "hold",
                {"key": "http"},
                allow_side_effects=False,
                deadline=time.time() + 5,
            )
        assert error.value.code == 429
        assert not waiting.done()
        release(tmp_path, "all")
        assert waiting.result(5) == "b"


def test_invalid_arguments_leave_other_calls_waiting(tmp_path, pool):
    with reports_service(tmp_path) as engine:
        caller = start_caller(engine)
        held = hold(pool, caller, tmp_path, "a")
        with pytest.raises(CapabilityError) as error:
            caller.call_service("reports", "hold", {"key": object()})
        assert error.value.code == 400
        release(tmp_path, "a")
        assert held.result(5) == "a"


def test_capability_and_execute_call_a_service_together(tmp_path, pool):
    with reports_service(tmp_path) as engine:
        caller = start_caller(engine)
        direct = hold(pool, caller, tmp_path, "a")
        relayed = pool.submit(invoke, engine, "caller", "relay", {"key": "b"})
        wait_until(lambda: (tmp_path / "b.started").exists() or relayed.done(), 5)
        release(tmp_path, "all")
        assert (direct.result(5), relayed.result(5)) == ("a", "b")


def test_reply_at_the_deadline_is_returned(pool):
    hub = AgentHub()
    link = hub.open(AttemptKey(uuid4(), 1), process=False)
    client = ServiceClient(Caller("caller", link=link), link)
    call = pool.submit(client.call, "reports", "hold", {}, timeout=0.3)
    _, request = hub.receive(timeout=5)
    with client._lock:
        # The reply takes the slot while the caller is giving up.
        time.sleep(0.5)
        client._waiting.pop(request.request_id).set_result("in time")
    assert call.result(5) == "in time"
    client.close()


@pytest.mark.parametrize("stopping", [False, True])
def test_waiting_call_fails_when_the_line_closes(pool, stopping):
    hub = AgentHub()
    link = hub.open(AttemptKey(uuid4(), 1))
    agent = Caller("caller", link=link)
    client = ServiceClient(agent, link)
    call = pool.submit(client.call, "reports", "hold", {}, timeout=30)
    wait_until(lambda: hub.receive(timeout=0.1) is not None, 5)
    if stopping:
        agent.control_events.stop_event.set()
    hub.close()

    with pytest.raises(CapabilityError) as error:
        call.result(5)
    assert error.value.code == 503
    assert isinstance(error.value, AgentStoppingError) is stopping
    with pytest.raises(CapabilityError) as error:
        client.call("reports", "hold", {}, timeout=30)
    assert error.value.code == 503
    link.close()


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="needs setitimer")
def test_interrupted_wait_leaves_nothing_behind():
    class Interrupted(Exception):
        pass

    def interrupt(*_):
        raise Interrupted

    link = AgentHub().open(AttemptKey(uuid4(), 1), process=False)
    client = ServiceClient(Caller("caller", link=link), link)
    previous = signal.signal(signal.SIGALRM, interrupt)
    try:
        signal.setitimer(signal.ITIMER_REAL, 0.2)
        with pytest.raises(Interrupted):
            client.call("reports", "hold", {}, timeout=5)
        assert client._waiting == {}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        client.close()


@pytest.mark.parametrize(
    "caller, worker",
    [(HoldingThreadCaller, ThreadWorker), (HoldingProcessCaller, ProcessWorker)],
    ids=["thread", "process"],
)
def test_stop_fails_waiting_calls_at_once(tmp_path, caller, worker):
    with reports_service(tmp_path, worker, replicas=3) as engine:
        template = AgentTemplate(caller, caller.Config(folder=tmp_path))
        engine.apply(DeploymentSpec("caller", template, 1))
        wait_until(lambda: len(list(tmp_path.glob("*.started"))) == 3, 10)
        engine.scale("caller", 0)
        assert read_outcome(tmp_path, timeout=3) == [503, 503, 503]
        wait_until(lambda: engine.memory.get_agent("caller") is None, 5)


def test_call_after_a_stop_is_refused(tmp_path):
    with reports_service(tmp_path) as engine:
        template = AgentTemplate(LateCaller, LateCaller.Config(folder=tmp_path))
        deploy_template(engine, template)
        engine.scale("caller", 0)
        assert read_outcome(tmp_path, timeout=3) == 503
    assert not (tmp_path / "late.started").exists()


def test_uncaught_stop_error_is_a_cancellation(tmp_path):
    with reports_service(tmp_path) as engine:
        errors = []
        engine.register_event(
            OrchestratorEvent.AGENT_ERROR, lambda **data: errors.append(data)
        )
        engine.apply(JobSpec("caller", AgentTemplate(UncaughtCaller)))
        wait_until((tmp_path / "a.started").exists, 5)
        engine.cancel("caller")
        wait_until(lambda: engine.workload("caller").result is not None, 3)
        assert engine.workload("caller").result is OutcomeKind.CANCELLED
        wait_until(lambda: engine.memory.get_agent("caller") is None, 5)
    # The engine has shut down: every event has been published.
    assert errors == []


def test_uncaught_stop_error_in_line_is_a_cancellation(tmp_path, pool):
    """The orchestrator refuses the call before the agent knows that it has to stop."""
    with reports_service(tmp_path, replicas=1) as engine:
        errors = []
        engine.register_event(
            OrchestratorEvent.AGENT_ERROR, lambda **data: errors.append(data)
        )
        hold(pool, start_caller(engine), tmp_path, "first")
        engine.apply(JobSpec("late", AgentTemplate(SlowToStopCaller)))
        wait_until(lambda: engine.capability_broker._queued, 5)
        wait_until(lambda: engine.workload("late").ready, 5)
        engine.cancel("late")
        wait_until(lambda: engine.memory.get_agent("late") is None, 5)
        release(tmp_path, "all")
    # The engine has shut down: every event has been published.
    assert errors == []


def test_on_close_can_call_a_service_after_a_natural_end(tmp_path):
    before = set(threading.enumerate())
    with reports_service(tmp_path) as engine:
        config = ClosingCaller.Config(folder=tmp_path)
        engine.apply(JobSpec("caller", AgentTemplate(ClosingCaller, config)))
        assert read_outcome(tmp_path, timeout=5).startswith("workers")
        wait_until(lambda: engine.workload("caller").result is not None, 5)
        assert engine.workload("caller").result is OutcomeKind.SUCCEEDED
        # The answers reached it without a thread to carry them.
        started = {thread.name for thread in set(threading.enumerate()) - before}
        assert not started & {"AgentReader", "AgentWriter"}


def test_on_close_cannot_call_a_service_after_a_stop(tmp_path):
    with reports_service(tmp_path) as engine:
        config = ClosingCaller.Config(folder=tmp_path, until_stopped=True)
        deploy_template(engine, AgentTemplate(ClosingCaller, config))
        engine.scale("caller", 0)
        assert read_outcome(tmp_path, timeout=3) == 503


def test_replaced_caller_can_call_again(tmp_path, pool):
    with reports_service(tmp_path) as engine:
        interrupted = hold(pool, start_caller(engine), tmp_path, "a")
        engine.scale("caller", 0)
        with pytest.raises(CapabilityError) as error:
            interrupted.result(3)
        assert error.value.code == 503
        wait_until(lambda: engine.memory.get_agent("caller") is None, 5)
        engine.scale("caller", 1)
        wait_for(lambda: engine.capability_broker.is_ready("caller"))
        call = hold(pool, engine.memory.get_agent("caller").instance, tmp_path, "b")
        release(tmp_path, "b")
        assert call.result(5) == "b"


def test_stop_fails_the_service_call_of_a_running_capability(tmp_path, pool):
    with reports_service(tmp_path) as engine:
        start_caller(engine)
        relayed = pool.submit(invoke, engine, "caller", "relay", {"key": "a"})
        wait_until((tmp_path / "a.started").exists, 5)
        engine.scale("caller", 0)
        with pytest.raises(CapabilityError) as error:
            relayed.result(3)
        assert error.value.code == 500
        assert "AgentStoppingError" in str(error.value)
