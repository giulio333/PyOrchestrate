"""Check a plugin of an agent against the rules every one of them follows."""

import threading
import time
from collections.abc import Callable

from PyOrchestrate.core.base.base import BaseClass
from PyOrchestrate.core.plugins.plugin_protocols import PluginProtocol
from PyOrchestrate.core.workloads.spec import _check_pickle, _key, _prepare_input

__all__ = ["check_plugin"]

# How long finalize() may take: the time an agent has to stop, by default.
_FINALIZE_SECONDS = 10.0
# How long a whole start and stop may take before it counts as hung.
_HANG_SECONDS = 60.0

PluginFactory = Callable[[], PluginProtocol]


def check_plugin(
    factory: PluginFactory,
    *,
    broken: PluginFactory | None = None,
    process: bool = True,
) -> None:
    """Check the required rules of a plugin of an agent, from a test.

    It opens the resources for real, and stops at the first rule that is broken.
    It does not check what the plugin logs, how long `initialize()` waits, or
    what happens when the resource drops later.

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
    _call("finalize() without initialize()", unused.finalize)
    _run_within_limit(plugin, _start_and_stop)
    if broken is not None:
        _run_within_limit(_as_apply_takes_it(_make(broken), process)[0], _fail_to_start)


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


def _run_within_limit(plugin: PluginProtocol, lifecycle: Lifecycle) -> None:
    """Run a lifecycle on one thread, as an agent does, and do not wait forever."""
    step = ["initialize()"]
    errors: list[BaseException] = []

    def run() -> None:
        try:
            lifecycle(plugin, step)
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=run, name="check_plugin", daemon=True)
    thread.start()
    thread.join(_HANG_SECONDS)
    if thread.is_alive():
        raise AssertionError(f"{step[0]} did not return in {_HANG_SECONDS} seconds")
    if errors:
        raise errors[0]


def _start_and_stop(plugin: PluginProtocol, step: list[str]) -> None:
    before = set(threading.enumerate())
    _call("initialize()", plugin.initialize)
    if not getattr(plugin, "available", True):
        raise AssertionError("the plugin is not available after initialize()")
    step[0] = "finalize()"
    started = time.monotonic()
    _call("finalize()", plugin.finalize)
    _call("finalize() called twice", plugin.finalize)
    seconds = time.monotonic() - started
    if seconds > _FINALIZE_SECONDS:
        raise AssertionError(f"finalize() took {seconds:.1f} seconds")
    if getattr(plugin, "available", False):
        raise AssertionError("the plugin is still available after finalize()")
    _expect_no_new_thread(before)


def _expect_no_new_thread(before: set[threading.Thread]) -> None:
    for thread in set(threading.enumerate()) - before:
        thread.join(1.0)
        if thread.is_alive():
            raise AssertionError(f"finalize() left a thread running: {thread.name}")


def _fail_to_start(plugin: PluginProtocol, step: list[str]) -> None:
    try:
        plugin.initialize()
    except Exception:
        pass
    else:
        raise AssertionError("initialize() of the broken plugin did not raise")
    step[0] = "finalize()"
    _call("finalize() after a failed initialize()", plugin.finalize)
    if getattr(plugin, "available", False):
        raise AssertionError("the plugin is available after a failed initialize()")
