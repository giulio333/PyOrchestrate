"""Check a plugin of an agent against the rules every one of them follows."""

import inspect
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from loguru import logger

from PyOrchestrate.core.base.base import BaseClass
from PyOrchestrate.core.plugins.plugin_protocols import PluginProtocol
from PyOrchestrate.core.workloads.spec import _check_pickle, _key, _prepare_input

__all__ = ["check_plugin"]

# How long finalize() may take: the time an agent has to stop, by default.
_FINALIZE_SECONDS = 10.0
# How long a whole start and stop may take before it counts as hung.
_HANG_SECONDS = 60.0

PluginFactory = Callable[[], PluginProtocol]


class _Owner:
    """What a plugin may ask of its agent, standing in for one."""

    name = "check_plugin"
    generation_id = 0
    logger = logger

    def send_message(self, message: object) -> None:
        pass


def check_plugin(
    factory: PluginFactory,
    *,
    broken: PluginFactory | None = None,
    process: bool = True,
) -> None:
    """Check the required rules of a plugin of an agent, from a test.

    It opens the resources for real, and stops at the first rule that is broken.
    `set_owner()` gets a stand-in for the agent, with `name`, `generation_id`,
    `logger` and `send_message()`. It does not check what the plugin logs, what
    `__init__()` opens, how long `initialize()` waits, what happens when the
    resource drops later, or that a plugin with a resource of its own has
    `required` and `available`.

    ```python
    from PyOrchestrate.core.plugins import SocketType, ZeroMQPushPull
    from PyOrchestrate.core.plugins.testing import check_plugin


    def test_the_plugin():
        check_plugin(lambda: ZeroMQPushPull("tcp://127.0.0.1:5599", SocketType.PUSH))
    ```

    Args:
        factory: Returns a new plugin, not initialized, on every call.
        broken: Returns a plugin whose `initialize()` must fail, to check what
            happens then.
        process: Whether the plugin is used in process agents too, which need it
            to be picklable.

    Raises:
        AssertionError: If a rule is broken.
    """
    first, second = _make(factory), _make(factory)
    _refuse_held_plugins(first)
    plugin, key = _as_apply_takes_it(first, process)
    if key != _as_apply_takes_it(second, process)[1]:
        raise AssertionError(
            "two plugins made the same way are not equal: __init__() must not "
            "keep a timestamp or a random value"
        )
    unused, _ = _as_apply_takes_it(_make(factory), process)
    _run_within_limit(unused, _stop_unstarted, "finalize() without initialize()")
    _run_within_limit(plugin, _start_and_stop, "initialize()")
    if broken is not None:
        failing = _as_apply_takes_it(_make(broken), process)[0]
        _run_within_limit(failing, _fail_to_start, "initialize()")


def _make(factory: PluginFactory) -> PluginProtocol:
    plugin = factory()
    if not isinstance(plugin, PluginProtocol):
        raise AssertionError(f"not a PluginProtocol: {type(plugin).__name__}")
    return plugin


def _refuse_held_plugins(plugin: PluginProtocol) -> None:
    for name, value in getattr(plugin, "__dict__", {}).items():
        if isinstance(value, PluginProtocol):
            raise AssertionError(
                f"the plugin holds another plugin in {name}: let the agent "
                "connect the two"
            )


def _as_apply_takes_it(
    plugin: PluginProtocol, process: bool
) -> tuple[PluginProtocol, object]:
    """Return the copy an agent would get, and what `apply()` compares."""
    try:
        holder = BaseClass.Plugin(checked=plugin)
        owned = _prepare_input(holder, BaseClass.Plugin, "plugin")
        if process:
            _check_pickle(owned, "plugin")
        return owned.checked, _key(owned, "plugin")
    except ValueError as error:
        raise AssertionError(f"apply() refuses the plugin: {error}") from error


def _call(what: str, action: Callable[[], None]) -> None:
    try:
        action()
    except Exception as error:
        raise AssertionError(f"{what} raised {error!r}") from error


Lifecycle = Callable[[PluginProtocol, list[str]], None]


def _run_within_limit(
    plugin: PluginProtocol, lifecycle: Lifecycle, first_step: str
) -> None:
    """Run a lifecycle on one thread, as an agent does, and do not wait forever."""
    step = [first_step]
    errors: list[BaseException] = []

    def run() -> None:
        try:
            _call("set_owner()", lambda: plugin.set_owner(_Owner()))
            lifecycle(plugin, step)
        except BaseException as error:
            errors.append(error)
            # A socket left open would keep the test process from ending.
            with suppress(Exception):
                plugin.finalize()

    thread = threading.Thread(target=run, name="check_plugin", daemon=True)
    thread.start()
    thread.join(_HANG_SECONDS)
    if thread.is_alive():
        raise AssertionError(f"{step[0]} did not return in {_HANG_SECONDS} seconds")
    if errors:
        raise errors[0]


def _available(plugin: PluginProtocol, without: bool) -> Any:
    """Read `available`, or return `without` for a plugin that does not have it."""
    missing = object()
    if inspect.getattr_static(plugin, "available", missing) is missing:
        return without
    try:
        return getattr(plugin, "available")
    except Exception as error:
        raise AssertionError(f"available raised {error!r}") from error


def _stop_unstarted(plugin: PluginProtocol, step: list[str]) -> None:
    _call("finalize() without initialize()", plugin.finalize)


def _start_and_stop(plugin: PluginProtocol, step: list[str]) -> None:
    if _available(plugin, False):
        raise AssertionError("the plugin is available before initialize()")
    before = set(threading.enumerate())
    _call("initialize()", plugin.initialize)
    if not _available(plugin, True):
        raise AssertionError("the plugin is not available after initialize()")
    _stop(plugin, step, before, "")


def _fail_to_start(plugin: PluginProtocol, step: list[str]) -> None:
    before = set(threading.enumerate())
    try:
        plugin.initialize()
    except Exception:
        pass
    else:
        raise AssertionError("initialize() of the broken plugin did not raise")
    _stop(plugin, step, before, " after a failed initialize()")


def _stop(
    plugin: PluginProtocol,
    step: list[str],
    before: set[threading.Thread],
    after: str,
) -> None:
    """Check what finalize() owes, whether initialize() succeeded or not."""
    step[0] = "finalize()"
    started = time.monotonic()
    _call(f"finalize(){after}", plugin.finalize)
    _call(f"finalize() called twice{after}", plugin.finalize)
    seconds = time.monotonic() - started
    if seconds > _FINALIZE_SECONDS:
        raise AssertionError(f"finalize() took {seconds:.1f} seconds")
    if _available(plugin, False):
        raise AssertionError(f"the plugin is still available after finalize(){after}")
    _expect_no_new_thread(before)


def _expect_no_new_thread(before: set[threading.Thread]) -> None:
    for thread in set(threading.enumerate()) - before:
        thread.join(1.0)
        if thread.is_alive():
            raise AssertionError(f"finalize() left a thread running: {thread.name}")
