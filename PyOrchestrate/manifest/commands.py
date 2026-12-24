"""The local CLI commands: check a manifest, or run it in the foreground."""

import argparse
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
import inspect
import multiprocessing
from multiprocessing import resource_tracker
from multiprocessing.process import BaseProcess
import os
from pathlib import Path
import signal
import sys
from threading import Thread
from typing import NoReturn

from PyOrchestrate.core.agent.base_agent import AgentProtocol, BaseAgent
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.workloads.config_map import prepare_config_map
from PyOrchestrate.core.workloads.spec import prepare_spec
from PyOrchestrate.manifest.compiler import (
    CommandsConfig,
    CompiledManifest,
    compile_manifest,
)
from PyOrchestrate.manifest.runtime import ManifestRuntime
from PyOrchestrate.manifest.yaml_loader import ManifestError, load_manifest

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


def load_agents(reference: str, *, app_dir: Path) -> Mapping[str, type[AgentProtocol]]:
    """Import the agent classes a manifest may name.

    Args:
        reference: ``module`` for the concrete agent classes defined in that
            module, by class name; ``module:attribute`` for a mapping of names
            to agent classes. The module is imported, so it runs as code.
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
        raise ManifestError(
            f"{where}: cannot import {name!r}: {type(error).__name__}: {error}"
        ) from error
    if not separator:
        agents = {
            value.__name__: value
            for value in vars(module).values()
            if _is_agent(value) and value.__module__ == module.__name__
        }
        if not agents:
            raise ManifestError(f"{where}: the module defines no concrete agent class")
        return agents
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


@contextmanager
def _sigint_blocked() -> Iterator[None]:
    """Block SIGINT in the threads started meanwhile, and in their children.

    Ctrl+C reaches every process in the terminal's foreground group. An agent
    killed by it skips ``on_stop``, and one waiting on its stop event leaves the
    event locked, so the engine hangs setting it. Agents are launched by the
    engine's threads and inherit their mask: only this process gets the signal.
    """
    if not hasattr(signal, "pthread_sigmask"):  # Windows
        yield
        return
    if multiprocessing.get_start_method() != "fork":
        # Python 3.11 unblocks SIGINT in the thread that starts the tracker. It
        # must not be the one that launches the first agent.
        resource_tracker.ensure_running()
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def _admit(
    orchestrator: Orchestrator,
    manifest: CompiledManifest,
    agents: Mapping[str, type[AgentProtocol]],
    stopping: Callable[[], bool],
) -> None:
    """Start the engine and hand it every resource, unless a stop arrives."""
    orchestrator.manifest_runtime = ManifestRuntime(orchestrator, manifest, agents)
    maps = {spec.name: prepare_config_map(spec) for spec in manifest.config_maps}
    deployments = []
    # Before taking the lock, because clients would wait for the validators.
    for deployment in manifest.deployments:
        if stopping():
            return
        deployments.append(prepare_spec(deployment, config_maps=maps))
    # As one change: a client sees all the resources, at generation 1.
    with orchestrator._changing():
        for service in manifest.services:
            orchestrator.apply_service(service)
        with _sigint_blocked():
            orchestrator.start()
        for config_map in manifest.config_maps:
            orchestrator.apply_config_map(config_map)
        for prepared in deployments:
            if stopping():
                return
            orchestrator._accept(prepared)
    address = orchestrator.gateway_address
    suffix = f" (gateway: http://{address[0]}:{address[1]})" if address else ""
    print(f"Manifest started{suffix}", flush=True)


def run_manifest(
    manifest: CompiledManifest,
    agents: Mapping[str, type[AgentProtocol]],
    *,
    command_port: int | None = None,
) -> None:
    """Run a manifest until a signal or a ``shutdown`` command, then stop the agents.

    Call it from the main thread, the only one that can handle signals.
    ``Manifest started`` on stdout means the resources were admitted, not that
    the replicas are ready.

    Args:
        manifest: The validated specs.
        agents: The agent classes a manifest applied later may name.
        command_port: Port on ``127.0.0.1`` for the command interface, in place
            of the manifest's. None keeps what the manifest says: without a
            ``commands`` section the interface is disabled.

    Raises:
        SurvivingAgentsError: If agents are still alive after the shutdown.
    """
    commands = manifest.commands
    if command_port is not None:
        commands = replace(commands or CommandsConfig(), port=command_port)
    with _stop_signals() as stopping:
        orchestrator = Orchestrator(
            Orchestrator.Config(
                run_mode=RunMode.DAEMON,
                max_workers=manifest.max_workers,
                gateway=manifest.gateway,
                enable_command_interface=commands is not None,
                command_zmq_address=f"tcp://127.0.0.1:{commands.port if commands else 0}",
                allowed_commands=commands.allow if commands else None,
            )
        )
        try:
            _admit(orchestrator, manifest, agents, stopping)
            # The signal sets a flag, not an Event: that can deadlock with the
            # wait it interrupts. The engine closes on a remote shutdown.
            closed = orchestrator._controller.closed
            while not stopping() and not closed.wait(_STOP_POLL):
                pass
        finally:
            survivors = orchestrator.shutdown()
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
            run_manifest(manifest, agents, command_port=args.command_port)
    except SurvivingAgentsError as error:
        print(f"Error: {error}", file=sys.stderr)
        _abandon_agents()
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0
