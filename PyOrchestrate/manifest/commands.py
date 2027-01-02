"""The local CLI commands: check a manifest, or run it in the foreground."""

import argparse
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
import inspect
import multiprocessing
from multiprocessing.process import BaseProcess
import os
from pathlib import Path
import signal
import sys
from threading import Thread
from types import ModuleType
from typing import NoReturn

from PyOrchestrate._cli_screen import show_failure
from PyOrchestrate.core.agent.base_agent import AgentProtocol, BaseAgent
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.permissions import ClientPermissions
from PyOrchestrate.core.workloads.config_map import prepare_config_map
from PyOrchestrate.core.workloads.spec import WorkloadSpec, prepare_spec
from PyOrchestrate.manifest.compiler import (
    CommandsConfig,
    CompiledManifest,
    compile_manifest,
)
from PyOrchestrate.manifest.runtime import ManifestRuntime
from PyOrchestrate.manifest.run_console import RunConsole, name_width
from PyOrchestrate.manifest.yaml_loader import (
    DEFAULT_MANIFEST,
    ManifestError,
    load_manifest,
)
from PyOrchestrate.utilities.logguru import LoggerFactory

_STOP_POLL = 0.2


class SurvivingAgentsError(RuntimeError):
    """Agents were still alive when the shutdown ended."""


def _is_agent(value: object) -> bool:
    return (
        isinstance(value, type)
        and issubclass(value, BaseAgent)
        and issubclass(value, (Thread, BaseProcess))
        and not inspect.isabstract(value)
    )


def _agents_of(module: ModuleType, where: str) -> dict[str, type[AgentProtocol]]:
    """Collect the agents a module defines, or a package takes from its own files."""
    found = [value for value in vars(module).values() if _is_agent(value)]
    own = {cls.__name__: cls for cls in found if cls.__module__ == module.__name__}
    imported: dict[str, type[AgentProtocol]] = {}
    for cls in found:
        # What the package defines itself replaces what it imports.
        if cls.__name__ in own or not cls.__module__.startswith(f"{module.__name__}."):
            continue
        known = imported.setdefault(cls.__name__, cls)
        if known is not cls:
            raise ManifestError(
                f"{where}: {cls.__name__!r} is defined in both {known.__module__} "
                f"and {cls.__module__}; use MODULE:ATTRIBUTE to name them"
            )
    if own or imported:
        return own | imported
    if hasattr(module, "__path__"):
        # The whole path, because an installed package may have the same name.
        init = Path(list(module.__path__)[0], "__init__.py")
        raise ManifestError(
            f"{where}: the package exposes no concrete agent class of its own files: "
            f"import them in {init}"
        )
    raise ManifestError(f"{where}: the module defines no concrete agent class")


def load_agents(reference: str, *, app_dir: Path) -> Mapping[str, type[AgentProtocol]]:
    """Import the agent classes a manifest may name.

    Args:
        reference: ``module`` for the concrete agent classes defined in that
            module or, for a package, defined in its submodules and imported by
            it, by class name; ``module:attribute`` for a mapping of names to
            agent classes. The module is imported, so it runs as code.
        app_dir: Directory put first on ``sys.path``. Agent processes inherit it.

    Returns:
        The agent classes by the name a manifest uses.

    Raises:
        ManifestError: If the module cannot be imported or offers no agents.
    """
    where = f"--agents {reference}"
    name, separator, attribute = reference.partition(":")
    sys.path.insert(0, str(app_dir.resolve()))
    try:
        module = import_module(name)
    except (Exception, SystemExit) as error:
        if isinstance(error, ModuleNotFoundError) and error.name == name:
            raise ManifestError(
                f"{where}: no module {name!r} in {app_dir.resolve()}; "
                "pass --agents or --app-dir"
            ) from error
        raise ManifestError(
            f"{where}: cannot import {name!r}: {type(error).__name__}: {error}"
        ) from error
    if not separator:
        return _agents_of(module, where)
    mapping = getattr(module, attribute, None)
    if (
        not isinstance(mapping, Mapping)
        or not mapping
        or not all(isinstance(key, str) for key in mapping)
        or not all(_is_agent(value) for value in mapping.values())
    ):
        raise ManifestError(f"{where}: must be a mapping of names to agent classes")
    return mapping


@contextmanager
def _stop_signals() -> Iterator[Callable[[], bool]]:
    """Turn SIGINT and SIGTERM into a flag, restoring the handlers on exit."""
    owner = os.getpid()
    received = False

    def request_stop(signum, frame) -> None:
        nonlocal received
        if os.getpid() != owner:
            # A forked agent inherits this handler. It must still die when the
            # engine terminates it.
            if signum == signal.SIGTERM:
                signal.signal(signum, signal.SIG_DFL)
                os.kill(os.getpid(), signum)
            return
        received = True

    signals = (signal.SIGINT, signal.SIGTERM)
    previous = {signum: signal.signal(signum, request_stop) for signum in signals}
    try:
        yield lambda: received
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _admit(
    orchestrator: Orchestrator,
    manifest: CompiledManifest,
    agents: Mapping[str, type[AgentProtocol]],
    stopping: Callable[[], bool],
) -> bool:
    """Start the engine and hand it every resource, unless a stop arrives.

    Returns:
        Whether the engine has them all.
    """
    orchestrator.manifest_runtime = ManifestRuntime(orchestrator, manifest, agents)
    maps = {spec.name: prepare_config_map(spec) for spec in manifest.config_maps}
    workloads = []
    # Before taking the lock, because clients would wait for the validators. The Jobs
    # come last: they may call the Deployments.
    specs: tuple[WorkloadSpec, ...] = (*manifest.deployments, *manifest.jobs)
    for spec in specs:
        if stopping():
            return False
        prepared = prepare_spec(spec, config_maps=maps)
        declared = manifest.declared_jobs.get(spec.name, prepared.declaration)
        workloads.append(replace(prepared, declaration=declared))
    # As one change: a client sees all the resources, at generation 1.
    with orchestrator._changing():
        for service in manifest.services:
            orchestrator.apply_service(service)
        orchestrator.start()
        for config_map in manifest.config_maps:
            orchestrator.apply_config_map(config_map)
        for prepared in workloads:
            if stopping():
                return False
            orchestrator._accept(prepared, managed=True)
    return True


def _warn_of_stranded_jobs(
    manifest: CompiledManifest, commands: CommandsConfig | None
) -> None:
    """Name the ``manual`` Jobs that will wait forever, because no client can run them."""
    jobs = [job.name for job in manifest.jobs if job.start == "manual"]
    if commands is None:
        why = "the command interface is off"
    elif not ClientPermissions(commands.permissions()).some_client_has("run_job"):
        why = f"the commands allowed ({commands.described()}) do not include run_job"
    else:
        return
    if jobs:
        print(
            f"Warning: {why}, so nobody can run these Jobs: {', '.join(jobs)}",
            file=sys.stderr,
            flush=True,
        )


def run_manifest(
    manifest: CompiledManifest,
    agents: Mapping[str, type[AgentProtocol]],
    *,
    command_port: int | None = None,
    gateway_host: str | None = None,
    path: Path = Path(DEFAULT_MANIFEST),
) -> None:
    """Run a manifest until a signal or a ``shutdown`` command, then stop the agents.

    Call it from the main thread, the only one that can handle signals.
    ``Manifest started`` on stdout means the resources were admitted, not that
    the replicas are ready. A terminal has in its place what was started, and a line
    for each workload that gets ready, ends or fails. Jobs run as they would in any orchestrator, and it stays
    up when they have ended. The ``manual`` ones that no client is allowed to run are
    named on stderr.

    Args:
        manifest: The validated specs.
        agents: The agent classes a manifest applied later may name.
        command_port: Port on ``127.0.0.1`` for the command interface, in place
            of the manifest's. None keeps what the manifest says: without a
            ``commands`` section the interface is disabled.
        gateway_host: Address the gateway listens on. None keeps ``127.0.0.1``.
            It does nothing when the manifest has no gateway.
        path: The file of the manifest, to name it.

    Raises:
        SurvivingAgentsError: If agents are still alive after the shutdown.
    """
    commands = manifest.commands
    if command_port is not None:
        commands = replace(commands or CommandsConfig(), port=command_port)
    gateway = manifest.gateway
    if gateway is not None and gateway_host is not None:
        gateway = replace(gateway, host=gateway_host)
    console = RunConsole(path, manifest, commands)
    console.opening()
    _warn_of_stranded_jobs(manifest, commands)
    with _stop_signals() as stopping:
        orchestrator = Orchestrator(
            Orchestrator.Config(
                run_mode=RunMode.DAEMON,
                max_workers=manifest.max_workers,
                gateway=gateway,
                logger_config=manifest.logger,
                logs_collect_level=manifest.logs_collect_level,
                enable_command_interface=commands is not None,
                command_zmq_address=f"tcp://127.0.0.1:{commands.port if commands else 0}",
                allowed_commands=commands.permissions() if commands else None,
            )
        )
        try:
            if _admit(orchestrator, manifest, agents, stopping):
                console.started(orchestrator.gateway_address)
            # The signal sets a flag, not an Event: that can deadlock with the
            # wait it interrupts. The engine closes on a remote shutdown.
            closed = orchestrator._controller.closed
            while not stopping() and not closed.wait(_STOP_POLL):
                console.follow(orchestrator)
            console.stopping()
        finally:
            survivors = orchestrator.shutdown()
            console.closed()
        if survivors:
            raise SurvivingAgentsError(f"Agents still alive: {', '.join(survivors)}")


def _abandon_agents() -> NoReturn:
    """Exit with status 1 without waiting for agents that did not stop.

    The interpreter would otherwise join their threads and processes forever.
    """
    for child in multiprocessing.active_children():
        child.kill()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)


def execute(args: argparse.Namespace) -> int:
    """Carry out ``validate`` or ``run`` and return the exit status.

    When agents survive the shutdown of ``run`` it ends the process itself.
    """
    try:
        document = load_manifest(args.file)
        agents = load_agents(args.agents, app_dir=args.app_dir)
        try:
            manifest = compile_manifest(document, agents)
        except ManifestError as error:
            raise ManifestError(f"{args.file}: {error}") from error
        if args.command == "validate":
            print("Manifest valid")
        else:
            # Before the orchestrator, whose logger is the first.
            LoggerFactory._console = "verbose" if args.verbose else "agents"
            LoggerFactory._console_width = name_width(manifest)
            run_manifest(
                manifest,
                agents,
                command_port=args.command_port,
                gateway_host=args.gateway_host,
                path=args.file,
            )
    except SurvivingAgentsError as error:
        show_failure(str(error), error=True)
        _abandon_agents()
    except Exception as error:
        show_failure(str(error), error=True)
        return 1
    return 0
