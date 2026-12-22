"""The local CLI commands: check a manifest, or run it in the foreground."""

import argparse
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from importlib import import_module
import inspect
from multiprocessing.process import BaseProcess
import os
from pathlib import Path
import signal
import sys
from threading import Thread
import time

from PyOrchestrate.core.agent.base_agent import AgentProtocol, BaseAgent
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.manifest.compiler import CompiledManifest, compile_manifest
from PyOrchestrate.manifest.yaml_loader import ManifestError, load_manifest

_STOP_POLL = 0.2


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
    except Exception as error:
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
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)
        received = True

    signals = (signal.SIGINT, signal.SIGTERM)
    previous = {signum: signal.signal(signum, request_stop) for signum in signals}
    try:
        yield lambda: received
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _admit(
    orchestrator: Orchestrator, manifest: CompiledManifest, stopping: Callable[[], bool]
) -> None:
    """Start the engine and hand it every resource, unless a stop arrives."""
    for service in manifest.services:
        orchestrator.apply_service(service)
    orchestrator.start()
    for config_map in manifest.config_maps:
        orchestrator.apply_config_map(config_map)
    for deployment in manifest.deployments:
        if stopping():
            return
        orchestrator.apply(deployment)
    address = orchestrator.gateway_address
    suffix = f" (gateway: http://{address[0]}:{address[1]})" if address else ""
    print(f"Manifest started{suffix}", flush=True)


def run_manifest(
    manifest: CompiledManifest, *, command_port: int | None = None
) -> None:
    """Run a manifest until SIGINT or SIGTERM, then stop the agents.

    Call it from the main thread, the only one that can handle signals.
    ``Manifest started`` on stdout means the resources were admitted, not that
    the replicas are ready.

    Args:
        manifest: The validated specs.
        command_port: Port on ``127.0.0.1`` for the command interface, limited
            to the ``production`` commands. None leaves it disabled.

    Raises:
        RuntimeError: If agents are still alive after the shutdown.
    """
    with _stop_signals() as stopping:
        orchestrator = Orchestrator(
            Orchestrator.Config(
                run_mode=RunMode.DAEMON,
                max_workers=manifest.max_workers,
                gateway=manifest.gateway,
                enable_command_interface=command_port is not None,
                command_zmq_address=f"tcp://127.0.0.1:{command_port or 0}",
                allowed_commands="production",
            )
        )
        try:
            _admit(orchestrator, manifest, stopping)
            # Not an Event: setting one from a signal handler can deadlock with
            # the wait it interrupts.
            while not stopping():
                time.sleep(_STOP_POLL)
        finally:
            survivors = orchestrator.shutdown()
        if survivors:
            raise RuntimeError(f"Agents still alive: {', '.join(survivors)}")


def execute(args: argparse.Namespace) -> int:
    """Carry out ``validate`` or ``run`` and return the exit status."""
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
            run_manifest(manifest, command_port=args.command_port)
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0
