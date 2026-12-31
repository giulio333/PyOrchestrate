import asyncio
import multiprocessing
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Coroutine
from contextlib import suppress
from functools import cached_property
import inspect
from typing import Any, ClassVar, final

from PyOrchestrate.core.agent.base_agent import BaseAgent
from PyOrchestrate.core.capabilities.declaration import is_coroutine
from PyOrchestrate.core.capabilities.errors import AgentStoppingError
from PyOrchestrate.core.capabilities.server import CapabilityServer

_STOP_CHECK = 0.1
"""Seconds between two looks at whether the agent has to stop."""


class AsyncAgent(BaseAgent):
    """
    An agent whose code is asynchronous, for libraries that use `async`.

    What you write is `async def`, and runs in one event loop: `setup()`, `routine()`,
    which is the work, `on_close()`, and the capabilities. `call_service()` and
    `wait_for_stop()` are awaited. Only `on_stop()` is a plain `def`, because it runs
    where `stop()` is called.

    The agent is ready when `setup()` ends. It ends when `routine()` returns, and fails
    when it raises. When the agent is asked to stop, `routine()` is cancelled where it
    waits; `on_close()` runs in every case.

    The only error of an `asyncio.TaskGroup` counts as if it were raised outside of the
    group: it fails the attempt, or reaches the caller of a capability.

    Warnings:
        Code that blocks, without an `await`, holds up everything else in the loop,
        capabilities included, and the agent does not notice that it has to stop. Run a
        blocking call with `asyncio.to_thread()`.

    Example:
        ```python
        import asyncio

        from PyOrchestrate.agent import AsyncProcessAgent, capability


        class Prices(AsyncProcessAgent):
            class Config(AsyncProcessAgent.Config):
                host: str = "127.0.0.1"
                port: int = 7000

            config: Config

            async def setup(self) -> None:
                self.reader, self.writer = await asyncio.open_connection(
                    self.config.host, self.config.port
                )

            async def routine(self) -> None:
                while line := await self.reader.readline():
                    price = line.decode().strip()
                    await self.call_service("shop", "update", {"price": price})

            async def on_close(self) -> None:
                self.writer.close()

            @capability(description="Follow one more product.", side_effects=True)
            async def follow(self, product: str) -> None:
                self.writer.write(f"{product}\\n".encode())
                await self.writer.drain()
        ```
    """

    _pyorchestrate_async: ClassVar[bool] = True

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Refuse a hook of the wrong kind, which would do nothing."""
        super().__init_subclass__(**kwargs)
        for name in ("setup", "routine", "on_close"):
            if not is_coroutine(getattr(cls, name)):
                raise TypeError(
                    f"{cls.__name__}.{name}() must be an 'async def': an AsyncAgent "
                    "awaits it"
                )
        if inspect.iscoroutinefunction(cls.on_stop):
            raise TypeError(
                f"{cls.__name__}.on_stop() must be a plain 'def': it runs where stop() "
                "is called, outside of the event loop"
            )

    @cached_property
    def _pyorchestrate_runner(self) -> asyncio.Runner:
        """The event loop, made at the first use: it cannot be sent to a process."""
        return asyncio.Runner()

    @cached_property
    def _pyorchestrate_stop(self) -> "_Stop":
        return _Stop(self, self._pyorchestrate_runner.get_loop())

    async def setup(self) -> None:
        """
        Performs initialization when the agent starts.

        Notes:
            It runs once, in the event loop of `routine()`. The agent is ready when it
            ends, so a connection opened here is open for who depends on the agent.

            A stop does not interrupt it: `routine()` is then not called. Give a limit
            to what may never end, with `asyncio.timeout()`: after a `cancel()` or a
            `scale()` of the orchestrator nothing else ends the agent.

            An exception fails the attempt, and `on_close()` runs all the same.
        """

    @final
    def execute(self) -> None:
        """
        @final

        Run `routine()` in the event loop, and cancel it when the agent is asked to stop.

        Warnings:
            Do not override this method.
        """
        super().execute()
        self._pyorchestrate_run(self._pyorchestrate_until_stop())

    @abstractmethod
    async def routine(self) -> None:
        """
        @abstractmethod

        Do the work of the agent.

        Notes:
            The agent ends when it returns. An exception fails the attempt.

            When the agent is asked to stop, `asyncio.CancelledError` is raised where it
            waits, once and within a tenth of a second. If it goes on all the same, so
            does the agent, as every other that ignores a stop.

            It is not called if the stop comes before.
        """
        # Not a bare docstring: see `LoopingAgent.cycle`.
        return None

    async def on_close(self) -> None:
        """
        Performs final cleanup when the agent is closing.

        Notes:
            It runs in the same event loop, after an error and after a stop too, and
            nothing cancels it. `setup()` may have failed before it opened everything.

            The tasks still running are cancelled after it, and the threads of
            `asyncio.to_thread()` are waited for.
        """

    async def call_service(
        self,
        service: str,
        capability: str,
        args: dict[str, Any],
        *,
        timeout: float = 5.0,
    ) -> Any:
        """Invoke a capability by Service name and return its JSON-ready result.

        It is `BaseAgent.call_service()`, to be awaited: the other tasks go on until the
        result arrives. The errors are the same.
        """
        client = self._pyorchestrate_services()
        return await client.call_async(service, capability, args, timeout=timeout)

    # A type checker is right that an agent cannot take the place of any other one here:
    # the code of an AsyncAgent is written with `await`.
    async def wait_for_stop(  # type: ignore[override]
        self, timeout: float | None = None
    ) -> bool:
        """Wait until the agent is asked to stop, and leave the event loop free.

        It is the whole `routine()` of an agent that only serves capabilities, and, with
        a timeout, a pause.

        In `routine()` it never returns True: the stop cancels `routine()`, so
        `asyncio.CancelledError` is raised here, with a timeout too. It does in the
        methods that a stop does not cancel, such as `setup()` and the capabilities.

        Args:
            timeout: The most seconds to wait. Without a limit if None.

        Returns:
            Whether the agent has been asked to stop: False if the time is over.
        """
        seen = self._pyorchestrate_stop.seen
        with suppress(TimeoutError):
            async with asyncio.timeout(timeout):
                await seen.wait()
        if not self.stopping:
            return False
        await seen.wait()  # The stop has come just now: routine() is cancelled here.
        return True

    def _pyorchestrate_run(self, coroutine: Coroutine[Any, Any, None]) -> None:
        """Run a coroutine in the event loop, and raise what made it fail."""
        try:
            self._pyorchestrate_runner.run(coroutine)
            return
        except asyncio.CancelledError as cancelled:
            raise RuntimeError(
                "Cancelled by the code of the agent, and not by a stop"
            ) from cancelled
        except BaseExceptionGroup as group:
            error = _error_of(group)
        raise error  # In the except, its trace would have the group as well.

    async def _pyorchestrate_until_stop(self) -> None:
        """Run `routine()` until it ends or a stop cancels it."""
        self._pyorchestrate_stop.routine = asyncio.current_task()
        if self.stopping:
            return
        try:
            await self.routine()
        except asyncio.CancelledError:
            if not self.stopping:
                raise

    def _pyorchestrate_call(self, hook: Callable[[], Any]) -> None:
        self._pyorchestrate_run(hook())

    def _pyorchestrate_answer(
        self, method: Callable[..., Any], arguments: dict[str, Any]
    ) -> Any:
        loop = self._pyorchestrate_runner.get_loop()
        try:
            return asyncio.run_coroutine_threadsafe(method(**arguments), loop).result()
        except BaseExceptionGroup as group:
            error = _error_of(group)
        raise error  # As in _pyorchestrate_run().

    def _pyorchestrate_stop_server(self, server: CapabilityServer) -> None:
        self._pyorchestrate_run(server.stop_async())

    def _pyorchestrate_close(self) -> None:
        super()._pyorchestrate_close()
        self._pyorchestrate_runner.close()


class _Stop:
    """The stop of an agent, brought into its event loop.

    A callback looks at it, and not a task: code that waits for `asyncio.all_tasks()`,
    or cancels them, must find only its own.
    """

    def __init__(self, agent: AsyncAgent, loop: asyncio.AbstractEventLoop) -> None:
        self.routine: asyncio.Task[None] | None = None
        """What a stop cancels, once."""
        self.seen = asyncio.Event()
        """Set in the same step: a wait in `routine()` ends with the cancellation."""
        self._agent, self._loop = agent, loop
        loop.call_soon(self._look)

    def _look(self) -> None:
        if not self._agent.stopping:
            self._loop.call_later(_STOP_CHECK, self._look)
            return
        if self.routine is not None:
            self.routine.cancel()
        self.seen.set()


def _error_of(group: BaseExceptionGroup) -> BaseException:
    """Return what made the code of the agent fail: the only error, or the group.

    The calls to a Service that a stop ended do not count, next to another error.
    """
    _, others = group.split(AgentStoppingError)
    if others is None:
        return AgentStoppingError()
    error: BaseException = others
    while isinstance(error, BaseExceptionGroup):
        if len(error.exceptions) > 1:
            return others
        (error,) = error.exceptions
    return error


class AsyncProcessAgent(AsyncAgent, multiprocessing.Process, ABC):
    """An `AsyncAgent` that runs in a process of its own."""

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new AsyncProcessAgent.

        Args:
            name (str): The agent's name. Defaults to None.
        """
        multiprocessing.Process.__init__(self, name=name)
        AsyncAgent.__init__(self, name=name, a_type="process", **kwargs)


class AsyncThreadAgent(AsyncAgent, threading.Thread, ABC):
    """An `AsyncAgent` that runs in a thread, with the event loop in it."""

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new AsyncThreadAgent.

        Args:
            name (str): The agent's name. Defaults to None.
        """
        threading.Thread.__init__(self, name=name, daemon=False)
        AsyncAgent.__init__(self, name=name, a_type="thread", **kwargs)
