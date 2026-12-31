"""`AsyncAgent`: its code runs in one event loop, and a stop cancels `routine()`."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
import functools
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Event
from time import monotonic, sleep, time
from typing import Any, AsyncIterator, Callable, Iterator
from uuid import uuid4

import pytest

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    ServiceSpec,
)
from PyOrchestrate.agent import (
    AsyncProcessAgent,
    AsyncThreadAgent,
    BaseThreadAgent,
    CapabilityError,
    NonRecoverableException,
    ServiceError,
    capability,
)
from PyOrchestrate.core.agent.raised_errors import raised_errors
from PyOrchestrate.core.agent.service_calls import service_calls
from PyOrchestrate.core.attempt import AttemptKey
from PyOrchestrate.core.capabilities import collect_capabilities
from PyOrchestrate.core.logs.line import trace_of
from PyOrchestrate.core.messages import CapabilityCall, CapabilityResult
from PyOrchestrate.core.utilities.agent_line import AgentHub
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for

pytestmark = pytest.mark.slow

LONG = 60.0
"""Seconds that no test waits to the end."""
CONNECTIONS = 100
CANCELLED = ("cancelled", None)


class Works:
    """Writes what happens in a file, which a process can do too.

    Its Config names the method that each hook runs.
    """

    config: Any
    runtime: Any
    call_service: Any
    wait_for_stop: Any
    control_events: Any

    def say(self, text: str) -> None:
        with Path(self.config.path).open("a") as file:
            file.write(f"{text}\n")

    async def setup(self) -> None:
        self.say("setup")
        await getattr(self, self.config.first)()

    async def routine(self) -> None:
        self.say("routine")
        await getattr(self, self.config.does)()

    async def on_close(self) -> None:
        await getattr(self, self.config.last)()
        self.say("closed")

    @asynccontextmanager
    async def resource(self) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await asyncio.sleep(0)
            self.say("released")

    async def nothing(self) -> None: ...

    async def ends(self) -> None:
        async with self.resource():
            await asyncio.sleep(0.01)

    async def fails(self) -> None:
        async with self.resource():
            raise ValueError("no feed")

    async def gives_up(self) -> None:
        raise NonRecoverableException("no use")

    async def waits(self) -> None:
        async with self.resource():
            await asyncio.sleep(LONG)

    def block(self) -> None:
        """Wait for the stop as another agent does, without an `await`."""
        self.control_events.stop_event.wait()

    async def blocks(self) -> None:
        self.block()

    async def blocks_then_waits(self) -> None:
        self.block()
        await self.waits()

    async def is_stopped_and_asks(self) -> None:
        # The loop has just looked at the stop, and does it again in a tenth of a second.
        await asyncio.sleep(0.01)
        self.control_events.stop_event.set()
        await self.asks_whether_to_stop()

    async def waits_for_the_stop(self) -> None:
        try:
            self.say(f"stop {await self.wait_for_stop()}")
        finally:
            self.say("waited")

    async def pauses(self) -> None:
        try:
            while not await self.wait_for_stop(0.03):
                pass
            self.say("stop True")
        finally:
            self.say("waited")

    async def asks_whether_to_stop(self) -> None:
        self.say(f"stop {await self.wait_for_stop(0)}")

    async def catches(self) -> None:
        try:
            await self.waits()
        except asyncio.CancelledError:
            self.say("caught")

    async def takes_its_time(self) -> None:
        try:
            await asyncio.sleep(LONG)
        finally:
            # Long enough to be interrupted, if the stop cancelled more than once.
            await asyncio.sleep(0.5)
            self.say("released")

    async def fails_to_release(self) -> None:
        try:
            await asyncio.sleep(LONG)
        finally:
            raise OSError("cannot close")

    async def cancels_itself(self) -> None:
        task = asyncio.create_task(asyncio.sleep(LONG))
        task.cancel()
        await task

    async def starts_a_task(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.task = asyncio.create_task(self.waits())

    async def finds_the_task(self) -> None:
        await asyncio.sleep(0)
        same = self.loop is asyncio.get_running_loop()
        self.say(f"same loop {same}, task done {self.task.done()}")

    async def counts_the_tasks(self) -> None:
        await asyncio.sleep(0.2)
        self.say(f"{len(asyncio.all_tasks())} task")

    async def uses_a_thread(self) -> None:
        await asyncio.to_thread(self.in_a_thread)

    def in_a_thread(self) -> None:
        self.block()
        sleep(0.5)  # Longer than the agent takes to cancel routine().
        self.say("thread ended")

    async def group(self, *works: str) -> None:
        async with asyncio.TaskGroup() as group:
            for work in works:
                group.create_task(getattr(self, work)())

    async def group_fails(self) -> None:
        await self.group("fails", "waits")

    async def nested_group_fails(self) -> None:
        await self.group("group_fails")

    async def group_gives_up(self) -> None:
        await self.group("gives_up", "waits")

    async def group_fails_twice(self) -> None:
        await self.group("fails", "fails")

    async def connects(self) -> None:
        await self.group(*["follow"] * CONNECTIONS)

    async def follow(self) -> None:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.config.port)
        try:
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            self.say("released")

    async def asks(self) -> None:
        await self.call_service("slow", "answer", {}, timeout=LONG)

    async def asks_many(self) -> None:
        await self.group("asks", "asks", "asks")

    async def fails_while_asking(self) -> None:
        await self.group("asks", "fails_to_release")

    async def asks_briefly(self) -> None:
        try:
            async with asyncio.timeout(0.2):
                await self.asks()
        except TimeoutError:
            self.say("gave up")

    async def asks_after_the_stop(self) -> None:
        try:
            await self.asks()
        except CapabilityError as error:
            self.say(f"{error.code}")


class WorksInThread(Works, AsyncThreadAgent):
    class Config(AsyncThreadAgent.Config):
        path: str
        first: str = "nothing"
        does: str = "nothing"
        last: str = "nothing"
        port: int = 0

    config: Config


class WorksInProcess(Works, AsyncProcessAgent):
    class Config(AsyncProcessAgent.Config):
        path: str
        first: str = "nothing"
        does: str = "nothing"
        last: str = "nothing"
        port: int = 0

    config: Config


class Slow(BaseThreadAgent):
    """Answers only when it is stopped, which comes after the end of its caller."""

    called = Event()

    def execute(self) -> None:
        self.wait_for_stop()

    @capability(description="Answers late", timeout=LONG)
    def answer(self) -> None:
        self.called.set()
        self.wait_for_stop(LONG)


def slow_called() -> None:
    assert Slow.called.wait(30)


both = pytest.mark.parametrize(
    "agent", [WorksInThread, WorksInProcess], ids=["thread", "process"]
)
Attempts = list[tuple[str, str | None]]
Run = Callable[..., tuple[Attempts, list[str]]]


def ended(engine: Orchestrator) -> Attempts:
    """How each attempt ended, for the agent: a cancelled Job only says that it was."""
    events = engine.event_bus.event_store.last(100, event_name="agent_terminated")
    return [
        (event.data["outcome"], event.data.get("reason"))
        for event in events
        if event.data["workload"] == "job"
    ]


@pytest.fixture
def run(tmp_path) -> Run:
    """Run an agent as a Job, and return how its attempts ended and what it wrote.

    With `stop_after` the Job is cancelled once the agent has written that word, or
    once that function returns.
    """
    said = tmp_path / "said"

    def has_said(word: str) -> bool:
        return said.exists() and word in said.read_text().splitlines()

    def run(
        agent: Any,
        does: str = "nothing",
        *,
        stop_after: str | Callable[[], object] | None = None,
        slow_service: bool = False,
        attempts: int = 1,
        **settings: Any,
    ):
        config = agent.Config(path=str(said), does=does, **settings)
        with running_engine() as engine:
            if slow_service:
                Slow.called.clear()
                serve(engine, "slow", Slow)
            engine.apply(JobSpec("job", AgentTemplate(agent, config), attempts))
            if stop_after is None:
                wait_for(lambda: engine.workload("job").result, 30)
            else:
                if isinstance(stop_after, str):
                    wait_for(lambda: has_said(stop_after), 30)
                else:
                    stop_after()
                if stop_after != "setup":
                    # Before, a stop cancels the start: how the agent ends is not read.
                    wait_for(lambda: engine.workload("job").ready, 30)
                engine.cancel("job")
            wait_for(lambda: ended(engine), 30)
            return ended(engine), said.read_text().splitlines()

    return run


def serve(engine: Orchestrator, name: str, agent: Any, *config: Any) -> None:
    engine.apply(DeploymentSpec(name, AgentTemplate(agent, *config)))
    engine.apply_service(ServiceSpec(name, name))
    wait_for(lambda: engine.capability_broker.is_ready(name), 30)


# How it ends.


@both
def test_the_agent_ends_when_routine_returns(run: Run, agent):
    attempts, said = run(agent, "ends")

    assert attempts == [("succeeded", None)]
    assert said == ["setup", "routine", "released", "closed"]


@both
def test_an_exception_in_routine_fails_the_attempt(run: Run, agent):
    attempts, said = run(agent, "fails")

    assert attempts == [("failed", "ValueError: no feed")]
    assert said == ["setup", "routine", "released", "closed"]


@both
def test_a_failed_setup_is_closed_without_a_routine(run: Run, agent):
    attempts, said = run(agent, first="fails")

    assert attempts == [("failed", "ValueError: no feed")]
    assert said == ["setup", "released", "closed"]


@both
def test_an_exception_in_on_close_fails_the_attempt(run: Run, agent):
    attempts, _ = run(agent, last="fails")

    assert attempts == [("failed", "ValueError: no feed")]


@both
@pytest.mark.parametrize("hook", ["first", "does", "last"])
@pytest.mark.parametrize("work", ["group_fails", "nested_group_fails"])
def test_the_only_error_of_a_group_is_the_reason(run: Run, agent, hook, work):
    attempts, _ = run(agent, **{hook: work})

    assert attempts == [("failed", "ValueError: no feed")]


@pytest.mark.parametrize("hook", ["first", "does", "last"])
def test_a_group_of_errors_stays_as_it_is(run: Run, hook):
    attempts, _ = run(WorksInThread, **{hook: "group_fails_twice"})

    reason = "ExceptionGroup: unhandled errors in a TaskGroup (2 sub-exceptions)"
    assert attempts == [("failed", reason)]


@both
def test_a_group_does_not_hide_that_trying_again_is_useless(run: Run, agent):
    attempts, _ = run(agent, "group_gives_up", attempts=3)

    assert attempts == [("failed", "NonRecoverableException: no use")]


def test_the_trace_of_an_error_in_a_group_is_only_its_own(tmp_path):
    agent = WorksInThread(config=WorksInThread.Config(path=str(tmp_path / "said")))
    with pytest.raises(ValueError) as caught:
        agent._pyorchestrate_run(agent.nested_group_fails())
    agent._pyorchestrate_close()

    trace = trace_of(caught.value)
    assert " in fails\n" in trace and trace.endswith("ValueError: no feed")
    assert "Group" not in trace and "\n\n" not in trace


@pytest.mark.parametrize("hook", ["first", "does", "last"])
def test_a_cancellation_without_a_stop_is_a_failure(run: Run, hook):
    attempts, _ = run(WorksInThread, **{hook: "cancels_itself"})

    reason = "RuntimeError: Cancelled by the code of the agent, and not by a stop"
    assert attempts == [("failed", reason)]


# How it stops.


@both
def test_a_stop_cancels_routine_and_waits_for_its_cleanup(run: Run, agent):
    attempts, said = run(agent, "waits", stop_after="routine")

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "released", "closed"]


@both
def test_a_stop_closes_every_connection(run: Run, agent):
    with socket.create_server(("127.0.0.1", 0), backlog=CONNECTIONS) as server:
        server.settimeout(30)
        accepted: list[socket.socket] = []

        def all_connected() -> None:
            accepted.extend(server.accept()[0] for _ in range(CONNECTIONS))

        port = server.getsockname()[1]
        try:
            attempts, said = run(agent, "connects", stop_after=all_connected, port=port)
            assert {connection.recv(1) for connection in accepted} == {b""}
        finally:
            for connection in accepted:
                connection.close()

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", *["released"] * CONNECTIONS, "closed"]


@both
def test_a_stop_during_setup_lets_it_end(run: Run, agent):
    _, said = run(agent, "waits", first="blocks", stop_after="setup")

    assert said == ["setup", "closed"]


@both
def test_a_stop_that_finds_the_loop_blocked_is_not_lost(run: Run, agent):
    attempts, said = run(agent, "blocks_then_waits", stop_after="routine")

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "released", "closed"]


@both
def test_a_stop_while_routine_returns_is_not_a_failure(run: Run, agent):
    attempts, said = run(agent, "blocks", stop_after="routine")

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "closed"]


@both
def test_routine_may_catch_the_cancellation_and_return(run: Run, agent):
    attempts, said = run(agent, "catches", stop_after="routine")

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "released", "caught", "closed"]


def test_routine_is_cancelled_once(run: Run):
    attempts, said = run(WorksInThread, "takes_its_time", stop_after="routine")

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "released", "closed"]


def test_a_stop_does_not_cancel_on_close(run: Run):
    attempts, said = run(
        WorksInThread, "waits", last="counts_the_tasks", stop_after="routine"
    )

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "released", "1 task", "closed"]


@both
def test_an_error_while_routine_closes_fails_the_attempt(run: Run, agent):
    attempts, _ = run(agent, "fails_to_release", stop_after="routine")

    assert attempts == [("failed", "OSError: cannot close")]


@both
def test_it_runs_and_stops_without_an_orchestrator(tmp_path, agent):
    said = tmp_path / "said"
    alone = agent("alone", config=agent.Config(path=str(said), does="waits"))
    alone.start()
    try:
        wait_for(lambda: said.exists() and "routine" in said.read_text(), 30)
    finally:
        alone.stop()
    alone.join(30)

    assert not alone.is_alive()
    assert said.read_text().splitlines() == ["setup", "routine", "released", "closed"]


# Waiting for the stop.


@both
@pytest.mark.parametrize("does", ["waits_for_the_stop", "pauses"])
def test_a_stop_cancels_the_wait_of_routine(run: Run, agent, does):
    attempts, said = run(agent, does, stop_after="routine")

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "waited", "closed"]


def test_routine_is_cancelled_even_if_it_asks_first(run: Run):
    attempts, said = run(WorksInThread, "is_stopped_and_asks")

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "closed"]


@both
def test_setup_sees_the_stop_it_waits_for(run: Run, agent):
    _, said = run(agent, "waits", first="waits_for_the_stop", stop_after="setup")

    assert said == ["setup", "stop True", "waited", "closed"]


@pytest.mark.parametrize(
    ("does", "stop_after", "answer"),
    [("blocks", "routine", "stop True"), ("nothing", None, "stop False")],
)
def test_on_close_knows_whether_it_was_stopped(run: Run, does, stop_after, answer):
    _, said = run(
        WorksInThread, does, last="asks_whether_to_stop", stop_after=stop_after
    )

    assert said == ["setup", "routine", answer, "closed"]


def test_a_pause_ends_by_itself(run: Run):
    attempts, said = run(WorksInThread, "asks_whether_to_stop")

    assert attempts == [("succeeded", None)]
    assert said == ["setup", "routine", "stop False", "closed"]


# One loop for everything.


@both
def test_a_task_of_setup_lives_until_on_close(run: Run, agent):
    _, said = run(agent, "finds_the_task", first="starts_a_task", last="finds_the_task")

    alive = "same loop True, task done False"
    assert said == ["setup", "routine", alive, alive, "closed", "released"]


def test_the_agent_waits_for_the_threads_it_uses(run: Run):
    attempts, said = run(WorksInThread, "uses_a_thread", stop_after="routine")

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "closed", "thread ended"]


def test_every_task_of_the_loop_is_of_the_user(run: Run):
    """Code that waits for `all_tasks()`, or cancels them, finds only its own."""
    _, said = run(WorksInThread, "counts_the_tasks")

    assert "1 task" in said


class SlowToStart(AsyncThreadAgent):
    started = Event()
    connected = Event()

    async def setup(self) -> None:
        self.started.set()
        while not self.connected.is_set():
            await asyncio.sleep(0.01)

    async def routine(self) -> None:
        await asyncio.sleep(LONG)


class Follows(BaseThreadAgent):
    found: list[bool] = []

    def execute(self) -> None:
        self.found.append(SlowToStart.connected.is_set())


def test_what_depends_on_it_finds_setup_done():
    with running_engine() as engine:
        engine.apply(DeploymentSpec("feed", SlowToStart))
        engine.apply(JobSpec("follows", Follows, depends_on=("feed",)))
        assert SlowToStart.started.wait(30)
        assert engine.workload("feed").ready == 0
        SlowToStart.connected.set()
        wait_for(lambda: engine.workload("follows").result, 30)

    assert Follows.found == [True]


class NotValid(WorksInThread):
    def validate_config(self) -> None:  # type: ignore[misc]
        raise ValueError("not valid")


def test_on_close_runs_even_if_setup_never_did(tmp_path):
    said = tmp_path / "said"
    agent = NotValid("alone", config=NotValid.Config(path=str(said)))
    agent.start()
    agent.join(30)

    assert said.read_text().splitlines() == ["closed"]


# What is written in the wrong way.


async def coroutine(self) -> None: ...


def plain(self) -> None: ...


@pytest.mark.parametrize("name", ["setup", "routine", "on_close"])
def test_a_hook_that_is_not_async_is_refused(name):
    with pytest.raises(TypeError, match=rf"Wrong\.{name}\(\) must be an 'async def'"):
        type("Wrong", (AsyncThreadAgent,), {"routine": coroutine, name: plain})


def in_a_coroutine(function: Any) -> Any:
    @functools.wraps(function)
    async def wrapper(self) -> Any: ...

    return wrapper


def test_a_decorator_does_not_hide_that_a_method_is_async():
    @functools.wraps(coroutine)
    def hides_it(self) -> Any:
        return coroutine(self)

    ping = capability(description="Answers")(in_a_coroutine(plain))
    methods = {"setup": in_a_coroutine(plain), "routine": hides_it, "ping": ping}
    made = type("Right", (AsyncThreadAgent,), methods)

    assert set(collect_capabilities(made)) == {"ping"}


def test_an_async_on_stop_is_refused():
    with pytest.raises(TypeError, match=r"Wrong\.on_stop\(\) must be a plain 'def'"):
        type("Wrong", (AsyncThreadAgent,), {"routine": coroutine, "on_stop": coroutine})


class PlainCapability(AsyncThreadAgent):
    async def routine(self) -> None: ...

    @capability(description="Not supported")
    def bad(self) -> str:
        return ""


class AsyncCapability(BaseThreadAgent):
    def execute(self) -> None: ...

    @capability(description="Not supported")
    async def bad(self) -> str:
        return ""


@pytest.mark.parametrize(
    ("agent", "message"),
    [
        (PlainCapability, "PlainCapability.bad: in an AsyncAgent a capability is an"),
        (AsyncCapability, "AsyncCapability.bad: only an AsyncAgent runs an 'async"),
    ],
)
def test_apply_refuses_a_capability_of_the_wrong_kind(agent, message):
    with running_engine() as engine:
        with pytest.raises(ValueError, match=message):
            engine.apply(DeploymentSpec("app", agent))


# Calling a Service.


@both
@pytest.mark.parametrize("does", ["asks", "asks_many"])
def test_a_stop_during_a_service_call_is_not_a_failure(run: Run, agent, does):
    attempts, said = run(agent, does, stop_after=slow_called, slow_service=True)

    assert attempts == [CANCELLED]
    assert said == ["setup", "routine", "closed"]


@both
def test_a_service_call_does_not_hide_the_error_next_to_it(run: Run, agent):
    attempts, _ = run(
        agent, "fails_while_asking", stop_after=slow_called, slow_service=True
    )

    assert attempts == [("failed", "OSError: cannot close")]


@both
def test_a_call_given_up_does_not_hold_the_agent(run: Run, agent):
    started = monotonic()
    attempts, said = run(agent, "asks_briefly", slow_service=True)

    assert attempts == [("succeeded", None)]
    assert said == ["setup", "routine", "gave up", "closed"]
    assert monotonic() - started < LONG / 2


def test_a_call_after_the_stop_is_refused(run: Run):
    _, said = run(
        WorksInThread,
        "waits",
        last="asks_after_the_stop",
        stop_after="routine",
        slow_service=True,
    )

    assert said == ["setup", "routine", "released", "503", "closed"]


class Busy(ServiceError):
    """Not now."""

    reason = "busy"


class Shop:
    """Its capabilities and its routine share a queue, in the same loop."""

    call_service: Any

    async def setup(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.orders: asyncio.Queue[str] = asyncio.Queue()
        self.taken = asyncio.Event()
        self.beats = 0

    async def routine(self) -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(self.beat())
            while True:
                self.last = await self.orders.get()
                self.taken.set()

    async def beat(self) -> None:
        while True:
            self.beats += 1
            await asyncio.sleep(0.01)

    @capability(description="Order and wait until it is taken.", side_effects=True)
    async def order(self, name: str) -> str:
        assert asyncio.get_running_loop() is self.loop
        await self.orders.put(name)
        await self.taken.wait()
        self.taken.clear()
        return self.last

    @capability(description="Ask another Service.", timeout=LONG)
    async def relay(self, seconds: float) -> int:
        before = self.beats
        await self.call_service("other", "rest", {"seconds": seconds}, timeout=LONG)
        return self.beats - before

    @capability(description="Take some time.", timeout=LONG)
    async def rest(self, seconds: float) -> str:
        Path(self.config.path).touch()  # type: ignore[attr-defined]
        await asyncio.sleep(seconds)
        return "rested"

    @capability(description="Fails as expected.", errors=[Busy])
    async def refuse(self) -> None:
        raise Busy("later")

    @capability(description="Fails in a group.", errors=[Busy])
    async def refuse_in_a_group(self, errors: list[str]) -> None:
        async def fail(error: str) -> None:
            raise (
                Busy("later", data={"minutes": 5})
                if error == "busy"
                else OSError(error)
            )

        async with asyncio.TaskGroup() as outer, asyncio.TaskGroup() as inner:
            outer.create_task(asyncio.sleep(0))
            for error in errors:
                inner.create_task(fail(error))


class ShopInThread(Shop, AsyncThreadAgent):
    class Config(AsyncThreadAgent.Config):
        path: str

    config: Config


class ShopInProcess(Shop, AsyncProcessAgent):
    class Config(AsyncProcessAgent.Config):
        path: str

    config: Config


shops = pytest.mark.parametrize(
    "agent", [ShopInThread, ShopInProcess], ids=["thread", "process"]
)


@contextmanager
def open_shop(agent: Any, path: Path, *names: str) -> Iterator[Orchestrator]:
    with running_engine() as engine:
        for name in names:
            serve(engine, name, agent, agent.Config(path=str(path)))
        yield engine


def ask(engine: Orchestrator, capability: str, **args: Any) -> Any:
    return engine.capability_broker.invoke_service(
        "shop", capability, args, allow_side_effects=True, deadline=time() + 30
    )


@shops
def test_a_capability_works_with_routine(tmp_path, agent):
    with open_shop(agent, tmp_path / "called", "shop") as engine:
        assert [ask(engine, "order", name=name) for name in "abc"] == ["a", "b", "c"]
        with pytest.raises(ServiceError) as refused:
            ask(engine, "refuse")

    assert (refused.value.reason, str(refused.value)) == ("busy", "later")


class Customer(AsyncThreadAgent):
    """Keeps what it is told when the shop refuses."""

    class Config(AsyncThreadAgent.Config):
        errors: list[str]

    config: Config
    told: list[tuple[type, int, str | None, Any, str]] = []

    async def routine(self) -> None:
        try:
            await self.call_service(
                "shop", "refuse_in_a_group", {"errors": self.config.errors}, timeout=30
            )
        except CapabilityError as error:
            self.told.append(
                (type(error), error.code, error.reason, error.data, str(error))
            )


@shops
@pytest.mark.parametrize(
    ("errors", "told"),
    [
        (["busy"], (ServiceError, 422, "busy", {"minutes": 5}, "later")),
        (["broken"], (CapabilityError, 500, None, None, "OSError: broken")),
    ],
)
def test_the_caller_is_told_the_only_error_of_a_group(tmp_path, agent, errors, told):
    Customer.told.clear()
    with open_shop(agent, tmp_path / "called", "shop") as engine:
        config = Customer.Config(errors=errors)
        engine.apply(JobSpec("customer", Customer, config=config))
        wait_for(lambda: engine.workload("customer").result, 30)

    assert Customer.told == [told]


def test_the_caller_is_told_of_a_group_with_more_errors(tmp_path):
    with open_shop(ShopInThread, tmp_path / "called", "shop") as engine:
        with pytest.raises(CapabilityError) as refused:
            ask(engine, "refuse_in_a_group", errors=["busy", "broken"])

    assert (refused.value.code, refused.value.reason) == (500, None)
    assert str(refused.value).startswith("ExceptionGroup: unhandled errors")


@shops
def test_a_capability_calls_a_service_and_leaves_the_loop_free(tmp_path, agent):
    with open_shop(agent, tmp_path / "called", "other", "shop") as engine:
        assert ask(engine, "relay", seconds=0.5) > 5


@shops
def test_a_stop_lets_the_call_in_progress_end(tmp_path, agent):
    called = tmp_path / "called"
    with (
        open_shop(agent, called, "shop") as engine,
        ThreadPoolExecutor(1) as callers,
    ):
        answer = callers.submit(ask, engine, "rest", seconds=1.0)
        wait_for(called.exists)
        engine.scale("shop", 0)

        # Well before the deadline of the call.
        assert answer.result(LONG / 2) == "rested"
        wait_for(lambda: engine.memory.get_agent("shop") is None, 30)


def test_a_call_that_comes_before_routine_is_answered(tmp_path):
    hub, key = AgentHub(), AttemptKey(uuid4(), 1)
    config = ShopInThread.Config(path=str(tmp_path / "called"))
    agent = ShopInThread("shop", config=config, link=hub.open(key, False))
    agent.control_events.execute_event.clear()
    agent.start()
    try:
        assert agent.state_events.ready_event.wait(30)
        hub.tell(key, CapabilityCall("one", "order", {"name": "a"}, time() + 30))
        sleep(0.1)
        agent.control_events.execute_event.set()

        def answer() -> CapabilityResult | None:
            received = hub.receive(0.1)
            message = None if received is None else received[1]
            return message if isinstance(message, CapabilityResult) else None

        assert wait_for(answer, 30) == CapabilityResult("one", "a")
    finally:
        agent.control_events.execute_event.set()
        agent.stop()
        agent.join(30)
        hub.close()
    assert not agent.is_alive()


class OnlyServes(AsyncThreadAgent):
    async def routine(self) -> None:
        await self.wait_for_stop()

    @capability(description="Answers.")
    async def ping(self) -> str:
        return "pong"


def test_an_agent_that_only_serves_waits_for_its_stop():
    with running_engine() as engine:
        serve(engine, "shop", OnlyServes)
        assert ask(engine, "ping") == "pong"
        engine.scale("shop", 0)
        wait_for(lambda: engine.memory.get_agent("shop") is None, 30)


ENDS_FIRST = """
import asyncio
import time
from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.agent import AsyncThreadAgent, capability

class Works(AsyncThreadAgent):
    async def routine(self) -> None:
        await asyncio.sleep(1)

    async def on_close(self) -> None:
        print("closed", self.termination_status.value)

    @capability(description="Answers.")
    async def ping(self) -> str:
        return "pong"

engine = Orchestrator(enable_command_interface=False)
engine.start()
engine.apply(JobSpec("job", Works))
# Python waits at exit only for the agents that have started by then.
while not engine.workload("job").ready:
    time.sleep(0.01)
"""


def test_it_closes_after_the_end_of_the_program(tmp_path):
    """Python then starts no more threads."""
    program = subprocess.run(
        [sys.executable, "-c", ENDS_FIRST],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])},
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert program.stdout.splitlines()[-1:] == ["closed success"]
    assert "Lifecycle failed" not in program.stdout + program.stderr


# What the console reads in the code.


def test_the_code_of_an_async_agent_is_read():
    calls = [(call.service, call.capability) for call in service_calls(ShopInThread)]
    assert calls == [("other", "rest")]

    (raised,) = raised_errors(ShopInThread, Shop.refuse)
    assert raised.error is Busy
