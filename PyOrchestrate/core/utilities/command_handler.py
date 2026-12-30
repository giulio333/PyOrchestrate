"""
Command Handler for PyOrchestrate CLI Interface

This module contains the CommandHandler class which processes external CLI commands
and provides structured responses. This separates command handling logic from the
core Orchestrator functionality.
"""

import json
import time
from datetime import datetime
from dataclasses import asdict
from PyOrchestrate.core.workloads.controller import WorkloadTypeError
from PyOrchestrate.core.workloads.state import WorkloadSnapshot
from PyOrchestrate.core.orchestrator.memory import AgentLifecycleState
from typing import TYPE_CHECKING, Any, Dict, List, Set

from PyOrchestrate import __version__
from PyOrchestrate.core.capabilities.service import (
    MAX_SERVICE_TIMEOUT,
    valid_name,
    valid_timeout,
)
from PyOrchestrate.core.logs.command import read_logs
from PyOrchestrate.core.orchestrator.call_ledger import Caller, client_name
from PyOrchestrate.core.orchestrator.event_store import EventRecord
from PyOrchestrate.core.orchestrator.service_call import Reply, ServiceCall
from PyOrchestrate.core.orchestrator.service_listing import list_services
from PyOrchestrate.core.utilities.messaging import ServiceMessage

if TYPE_CHECKING:
    from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator


# How the history names the clients that call a capability.
_SOURCES = {"cli": "cli", "mcp_server": "mcp", "web_interface": "console"}


class CommandPermissions:
    """
    Command permissions management for PyOrchestrate CLI interface.

    Provides predefined permission sets for different environments and
    utilities for command filtering.
    """

    # All available commands
    ALL_COMMANDS = {
        "ps",
        "scale_workload",
        "cancel_job",
        "run_job",
        "apply_manifest",
        "get_manifest",
        "status",
        "list_workloads",
        "workload_status",
        "stats",
        "history",
        "history-stats",
        "shutdown",
        "commands",
        "capabilities",
        "agent_classes",
        "connections",
        "reported_state",
        # In no other preset: what agents write may be confidential.
        "logs",
        "invoke",
        # A permission, not a command: it lets `invoke` call capabilities that
        # declare side effects. `execute_command` never runs it by itself.
        "invoke-control",
    }

    # Predefined permission sets
    PRODUCTION = {
        "ps",
        "get_manifest",
        "status",
        "list_workloads",
        "workload_status",
        "stats",
        "history",
        "history-stats",
        "commands",
        "capabilities",
        "agent_classes",
        "connections",
        "reported_state",
        "invoke",
    }

    DEVELOPMENT = ALL_COMMANDS.copy()

    READ_ONLY = {
        "ps",
        "get_manifest",
        "status",
        "list_workloads",
        "workload_status",
        "stats",
        "history",
        "history-stats",
        "commands",
        "capabilities",
        "agent_classes",
        "connections",
        "reported_state",
        "invoke",
    }

    MONITORING = {
        "list_workloads",
        "workload_status",
        "ps",
        "get_manifest",
        "status",
        "stats",
        "history",
        "history-stats",
        "commands",
        "capabilities",
        "agent_classes",
        "connections",
        "reported_state",
    }

    @classmethod
    def validate_commands(cls, commands: Set[str]) -> Set[str]:
        """
        Refuse unknown commands.

        Args:
            commands: Set of command names to validate

        Returns:
            A copy of the set

        Raises:
            ValueError: If some names are not commands, with a list of them
        """
        unknown = commands - cls.ALL_COMMANDS
        if unknown:
            names = ", ".join(sorted(map(repr, unknown)))
            raise ValueError(f"unknown commands in allowed_commands: {names}")
        return commands.copy()

    @classmethod
    def get_preset(cls, preset_name: str) -> Set[str]:
        """
        Get a predefined permission set.

        Args:
            preset_name: Name of the preset (production, development, read_only, monitoring)

        Returns:
            Set of allowed commands

        Raises:
            ValueError: If preset_name is not recognized
        """
        presets = {
            "production": cls.PRODUCTION,
            "development": cls.DEVELOPMENT,
            "read_only": cls.READ_ONLY,
            "monitoring": cls.MONITORING,
        }

        if preset_name.lower() not in presets:
            available = ", ".join(presets.keys())
            raise ValueError(
                f"Unknown preset '{preset_name}'. Available presets: {available}"
            )

        return presets[preset_name.lower()].copy()


class CommandException(Exception):
    """Custom exception for command handling errors."""

    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


def check_request_payload(payload: Any) -> None:
    """
    Reject a command request whose payload does not have the expected shape.

    The command endpoint answers anything that can reach its socket, so the
    shape is checked before a field is read: a payload of the wrong type used
    to fail inside the handler and come back as a Python internal, such as
    ``'str' object has no attribute 'get'``.

    Args:
        payload: The ``payload`` of the request ``ServiceMessage``.

    Raises:
        CommandException: With code 400, naming what is wrong.
    """
    if not isinstance(payload, dict):
        raise CommandException("Request payload must be an object", 400)

    command = payload.get("command")
    if command is not None and not isinstance(command, str):
        raise CommandException("'command' must be a string", 400)

    if not isinstance(payload.get("args", []), list):
        raise CommandException("'args' must be a list", 400)


class CommandHandler:
    """
    Handles external CLI commands for the orchestrator.

    This class processes commands received from the CLI interface and returns
    structured responses. It keeps the command logic separate from the core
    orchestrator functionality.
    """

    def __init__(
        self,
        orchestrator: "Orchestrator",
        allowed_commands: set[str] | str | None = None,
    ):
        """
        Initialize the command handler with an orchestrator reference.

        Args:
            orchestrator: The orchestrator instance to operate on
            allowed_commands: Set of allowed commands, preset name, or None for all commands
        """
        self.orchestrator = orchestrator
        self.logger = orchestrator.logger

        # psutil derives CPU usage from the delta between two consecutive
        # cpu_percent() calls on the same Process object, so a freshly built
        # one always answers 0.0. Keeping the objects alive across `stats`
        # requests is what makes the percentage meaningful.
        self._process_cache: Dict[int, Any] = {}

        # Process allowed_commands
        if allowed_commands is None:
            self.allowed_commands = CommandPermissions.ALL_COMMANDS.copy()
        elif isinstance(allowed_commands, str):
            self.allowed_commands = CommandPermissions.get_preset(allowed_commands)
        elif isinstance(allowed_commands, set):
            self.allowed_commands = CommandPermissions.validate_commands(
                allowed_commands
            )
        else:
            raise ValueError(
                "allowed_commands must be a set, string preset name, or None"
            )

        self.logger.debug(
            f"Command handler initialized with allowed commands: {sorted(self.allowed_commands)}"
        )

    def _require_allowed(self, command: str) -> None:
        if command not in self.allowed_commands:
            raise CommandException(
                message=f"Command '{command}' is not allowed. Allowed commands: {', '.join(sorted(self.allowed_commands))}",
                code=403,
            )

    def execute_command(
        self,
        command: str,
        args: list,
    ) -> dict:
        """Execute external commands and return structured responses.

        ``invoke`` is not among them, as its answer comes later: see `service_call`.

        Args:
            command: Name of the command.
            args: Its arguments.

        Returns:
            dict: The data of the response.
        """

        self._require_allowed(command)

        if command in ["ps"]:
            return self._cmd_list_agents()
        elif command in {
            "list_workloads",
            "workload_status",
            "scale_workload",
            "cancel_job",
            "run_job",
        }:
            return self._cmd_workload(command, args)
        elif command == "get_manifest":
            return self._cmd_get_manifest(args)
        elif command == "apply_manifest":
            return self._cmd_apply_manifest(args)
        elif command == "status" and args:
            return self._cmd_agent_status(
                args[0],
            )
        elif command == "status":
            return self._cmd_orchestrator_status()
        elif command == "stats":
            return self._cmd_stats()
        elif command == "history":
            return self._cmd_history(
                args,
            )
        elif command == "history-stats":
            return self._cmd_history_stats(
                args,
            )
        elif command == "commands":
            return self._cmd_allowed_commands()
        elif command == "capabilities":
            return self._cmd_capabilities(args)
        elif command == "agent_classes":
            return self._cmd_agent_classes(args)
        elif command == "connections":
            return self._cmd_connections(args)
        elif command == "reported_state":
            return self._cmd_reported_state(args)
        elif command == "logs":
            return self._cmd_logs(args)
        elif command == "shutdown":
            return self._cmd_shutdown()
        else:
            raise CommandException(f"Unknown command: {command}", code=400)

    def execute_command_msg(self, request_msg: ServiceMessage) -> ServiceMessage:
        """Execute a command from a ServiceMessage and return a ServiceMessage response.

        This is a non-breaking wrapper that allows callers to pass the full
        request `ServiceMessage` and receive a fully-formed `ServiceMessage`
        response (success or error). It uses the existing `execute_command`
        implementation internally.
        """
        # Expecting payload to be a dict with 'command', 'args', and optional 'request_id'
        payload = request_msg.payload if request_msg.payload is not None else {}
        try:
            check_request_payload(payload)
        except CommandException as ce:
            return ServiceMessage.create_command_response(
                sender="command_handler",
                status="error",
                error=str(ce),
                code=ce.code,
            )

        command = payload.get("command")
        args = payload.get("args", [])
        request_id = payload.get("request_id")

        if not command:
            return ServiceMessage.create_command_response(
                sender="command_handler",
                status="error",
                error="Command is required",
                code=400,
                request_id=request_id,
            )

        try:
            result = self.execute_command(command, args)
            return ServiceMessage.create_command_response(
                sender="command_handler",
                status="success",
                data=result,
                request_id=request_id,
            )
        except CommandException as ce:
            return ServiceMessage.create_command_response(
                sender="command_handler",
                status="error",
                error=str(ce),
                code=getattr(ce, "code", 500),
                request_id=request_id,
            )
        except Exception as e:
            return ServiceMessage.create_command_response(
                sender="command_handler",
                status="error",
                error=str(e),
                code=500,
                request_id=request_id,
            )

    def _cmd_list_agents(self) -> dict:
        """List all registered agents with their status."""
        try:
            agents_info = []
            for agent in self.orchestrator.memory.agents:

                agents_info.append(
                    {
                        "agent_name": agent.name,
                        "class_name": agent.agent_class.__name__,
                        "workload": agent.workload_name,
                        "revision": agent.workload_revision,
                        "config": (
                            agent.instance.config.to_dict()
                            if agent.is_initialized
                            else (
                                agent.config.to_dict()
                                if agent.config is not None
                                else None
                            )
                        ),
                        "alive": agent.is_alive(),
                        "lifecycle_state": agent.state.value,
                        "started": agent.state is AgentLifecycleState.RUNNING,
                        "in_queue": False,
                    }
                )

            return {
                "agents": agents_info,
                "running_count": sum(
                    item.active for item in self.orchestrator.workloads()
                ),
                "max_workers": self.orchestrator.config.max_workers,
                "waiting_count": sum(
                    item.queued for item in self.orchestrator.workloads()
                ),
            }

        except Exception as e:
            raise CommandException(f"Failed to list agents: {str(e)}", code=500)

    @staticmethod
    def _workload_data(snapshot: WorkloadSnapshot) -> dict:
        data = asdict(snapshot)
        data["workload_id"] = str(snapshot.workload_id)
        for name in ("instance_revisions", "depends_on", "waiting_for"):
            data[name] = list(data[name])
        data["result"] = snapshot.result.value if snapshot.result is not None else None
        return data

    def _cmd_workload(self, command: str, args: list) -> dict:
        engine = self.orchestrator
        if command == "list_workloads":
            if args:
                raise CommandException("list_workloads takes no arguments", 400)
            return {
                "workloads": [self._workload_data(item) for item in engine.workloads()]
            }
        count = 2 if command == "scale_workload" else 1
        if len(args) != count or not isinstance(args[0], str) or not args[0].strip():
            raise CommandException(f"Invalid arguments for {command}", 400)
        try:
            if command == "scale_workload":
                status = engine.scale(args[0], args[1])
            elif command == "cancel_job":
                status = engine.cancel(args[0])
            elif command == "run_job":
                status = engine.run_job(args[0])
            else:
                status = engine.workload(args[0])
        except KeyError as error:
            raise CommandException(f"Unknown workload {args[0]!r}", 404) from error
        except (WorkloadTypeError, RuntimeError) as error:
            raise CommandException(str(error), 409) from error
        except ValueError as error:
            # A run is asked only by name: what refuses it is the state it finds.
            code = 409 if command == "run_job" else 400
            raise CommandException(str(error), code) from error
        return self._workload_data(status)

    def _cmd_get_manifest(self, args: list) -> dict:
        """Describe the running resources as a manifest, and the Job named, if any."""
        from PyOrchestrate.manifest.runtime import runtime_of

        if len(args) > 1 or not all(isinstance(name, str) for name in args):
            raise CommandException("get_manifest takes at most the name of a Job", 400)
        try:
            described = runtime_of(self.orchestrator).describe(*args)
        except KeyError as error:
            raise CommandException(f"Unknown Job {args[0]!r}", 404) from error
        return {
            **described,
            **self._cmd_workload("list_workloads", []),
            "writable": "apply_manifest" in self.allowed_commands,
        }

    def _cmd_apply_manifest(self, args: list) -> dict:
        """Apply a manifest document, sent as data together with its options."""
        # Imported here: the manifest package builds on the orchestrator.
        from PyOrchestrate.manifest.runtime import (
            ManifestApplyError,
            ManifestConflict,
            runtime_of,
        )
        from PyOrchestrate.manifest.yaml_loader import ManifestError, check_document

        if len(args) != 2 or not isinstance(args[1], dict):
            raise CommandException("apply_manifest takes a document and options", 400)
        options: Dict[str, Any] = {
            "dry_run": False,
            "prune": False,
            "expected_generation": None,
            "expected_instance": None,
            "expected_jobs": None,
        }
        if unknown := args[1].keys() - options.keys():
            raise CommandException(f"Unknown options: {sorted(unknown)}", 400)
        options.update(args[1])
        for name in ("dry_run", "prune"):
            if not isinstance(options[name], bool):
                raise CommandException(f"{name} must be a boolean", 400)
        if type(options["expected_generation"]) not in (int, type(None)):
            raise CommandException("expected_generation must be an integer", 400)
        if not isinstance(options["expected_instance"], (str, type(None))):
            raise CommandException("expected_instance must be a string", 400)
        jobs = options["expected_jobs"]
        if jobs is not None and not (
            isinstance(jobs, dict)
            and all(isinstance(item, (str, type(None))) for item in jobs.values())
        ):
            raise CommandException("expected_jobs must map names to versions", 400)
        try:
            document = check_document(args[0])
            runtime = runtime_of(self.orchestrator)
            result = asdict(runtime.apply(document, **options))
            return {**result, "changes": list(result["changes"])}
        except ManifestError as error:
            code = 409 if isinstance(error, ManifestConflict) else 400
            raise CommandException(str(error), code) from error
        except ManifestApplyError as error:
            raise CommandException(str(error), 500) from error

    def _cmd_agent_status(
        self,
        agent_name: str,
    ) -> dict:
        """Get detailed status of a specific agent."""
        try:
            agent = self.orchestrator.memory.get_agent(agent_name)
            if not agent:
                raise CommandException(f"Agent {agent_name} not found", code=404)

            return {
                "name": agent.name,
                "alive": agent.is_alive(),
                "lifecycle_state": agent.state.value,
                "started": agent.state is AgentLifecycleState.RUNNING,
                "in_queue": False,
            }

        except CommandException:
            # The 404 above is raised inside this try, so without this clause it
            # was caught below and answered as `500 Failed to get status for X:
            # Agent X not found`. `status` was the only agent command that could
            # not report an unknown agent as such -- `start` and `stop` do.
            raise
        except Exception as e:
            raise CommandException(
                f"Failed to get status for {agent_name}: {str(e)}", code=500
            )

    def _cmd_orchestrator_status(
        self,
    ) -> dict:
        """Get overall orchestrator status, and the settings it runs with."""
        try:
            config = self.orchestrator.config
            allowed = config.allowed_commands
            gateway = self.orchestrator.gateway_address
            return {
                "total_agents": len(self.orchestrator.memory.agents),
                "running_agents": sum(
                    item.active for item in self.orchestrator.workloads()
                ),
                "max_workers": self.orchestrator.config.max_workers,
                "waiting_agents": sum(
                    item.queued for item in self.orchestrator.workloads()
                ),
                "command_interface_enabled": self.orchestrator.config.enable_command_interface,
                "command_zmq_address": (
                    self.orchestrator.config.command_zmq_address
                    if self.orchestrator.config.enable_command_interface
                    else None
                ),
                "run_mode": config.run_mode.value,
                "check_interval": config.check_interval,
                "min_ready_time": config.min_ready_time,
                "agent_start_timeout": config.agent_start_timeout,
                "agent_stop_timeout": config.agent_stop_timeout,
                "history_max_events": config.history_max_events,
                "history_max_calls": config.history_max_calls,
                "allowed": (
                    "all"
                    if allowed is None
                    else allowed.lower() if isinstance(allowed, str) else "custom"
                ),
                "gateway": f"{gateway[0]}:{gateway[1]}" if gateway else None,
            }

        except Exception as e:
            raise CommandException(
                f"Failed to get orchestrator status: {str(e)}", code=500
            )

    def _cmd_stats(
        self,
    ) -> dict:
        """Get real-time statistics of all agents."""
        try:
            agents_stats = []
            for agent in self.orchestrator.memory.agents:
                # Get basic agent info
                # A process agent is initialized before it is started, and its
                # `pid` is None until then. `psutil.Process(None)` is the
                # *current* process, so measuring on a None pid reported the
                # orchestrator's own figures as the agent's.
                pid = (
                    agent.instance.pid
                    if agent.is_initialized and hasattr(agent.instance, "pid")
                    else None
                )
                agent_stat: Dict[str, Any] = {
                    "name": agent.name,
                    "workload": agent.workload_name,
                    "revision": agent.workload_revision,
                    "alive": agent.is_alive(),
                    "lifecycle_state": agent.state.value,
                    "started": agent.state is AgentLifecycleState.RUNNING,
                    "in_queue": False,
                    "pid": pid,
                    "uptime": self._uptime_of(pid),
                }

                # Add process-specific stats if available
                if pid is not None:
                    try:
                        process = self._process_for(pid)
                        agent_stat.update(
                            {
                                "cpu_percent": process.cpu_percent(),
                                "memory_mb": round(
                                    process.memory_info().rss / 1024 / 1024, 2
                                ),
                                "memory_percent": process.memory_percent(),
                                "threads": process.num_threads(),
                            }
                        )
                    except Exception:
                        # If psutil is not available or process not accessible
                        agent_stat.update(
                            {
                                "cpu_percent": "N/A",
                                "memory_mb": "N/A",
                                "memory_percent": "N/A",
                                "threads": "N/A",
                            }
                        )
                else:
                    agent_stat.update(
                        {
                            "cpu_percent": "N/A",
                            "memory_mb": "N/A",
                            "memory_percent": "N/A",
                            "threads": "N/A",
                        }
                    )

                agents_stats.append(agent_stat)

            self._prune_process_cache(
                {stat["pid"] for stat in agents_stats if stat["pid"] is not None}
            )

            return {
                "timestamp": datetime.now().isoformat(),
                "orchestrator": {
                    "running_agents": sum(
                        item.active for item in self.orchestrator.workloads()
                    ),
                    "max_workers": self.orchestrator.config.max_workers,
                    "waiting_agents": sum(
                        item.queued for item in self.orchestrator.workloads()
                    ),
                },
                "agents": agents_stats,
            }

        except Exception as e:
            raise CommandException(f"Failed to get statistics: {str(e)}", code=500)

    def _process_for(self, pid: int):
        """Return the cached psutil.Process for `pid`, building it if needed.

        A process is rebuilt when the cached one is gone, which also covers a
        recycled pid: psutil compares the creation time, so a new agent reusing
        the pid of a dead one does not inherit its measurements.

        Args:
            pid: Process id of a running agent.

        Returns:
            psutil.Process: The process handle bound to `pid`.
        """
        import psutil

        process = self._process_cache.get(pid)

        if process is None or not process.is_running():
            process = psutil.Process(pid)
            self._process_cache[pid] = process

        return process

    def _prune_process_cache(self, live_pids: Set[int]) -> None:
        """Forget the cached processes of agents that are no longer running.

        Args:
            live_pids: Pids the orchestrator currently tracks.
        """
        for pid in set(self._process_cache) - live_pids:
            del self._process_cache[pid]

    def _uptime_of(self, pid: int | None) -> str:
        """Return how long a process has been running, or ``N/A``."""
        if pid is None:
            return "N/A"
        try:
            elapsed = int(time.time() - self._process_for(pid).create_time())
        except Exception:
            # psutil is not available or the process is gone.
            return "N/A"
        minutes, seconds = divmod(elapsed, 60)
        hours, minutes = divmod(minutes, 60)
        if hours > 0:
            return f"{hours}h {minutes}m {seconds}s"
        if minutes > 0:
            return f"{minutes}m {seconds}s"
        return f"{seconds}s"

    def _cmd_capabilities(self, args: list) -> dict:
        """List the Services with their replicas and capabilities.

        Args:
            args: Empty, or ``[service]`` for a single one.

        Returns:
            dict: What `list_services` returns.

        Raises:
            CommandException: 400 on malformed arguments, 404 on an unknown Service.
        """
        if len(args) > 1 or (args and not isinstance(args[0], str)):
            raise CommandException("Usage: capabilities [service]", code=400)
        try:
            return list_services(self.orchestrator, *args)
        except KeyError:
            raise CommandException(f"Unknown Service '{args[0]}'", code=404) from None

    def _cmd_reported_state(self, args: list) -> dict:
        """Return what the agents said last with ``report_state()``.

        Args:
            args: Empty, or ``[workload]`` for the replicas of a single one.

        Raises:
            CommandException: 400 on malformed arguments, 404 on an unknown workload.
        """
        if len(args) > 1 or (args and not isinstance(args[0], str)):
            raise CommandException("Usage: reported_state [workload]", code=400)
        try:
            states = self.orchestrator.reported_state(*args)
        except KeyError:
            raise CommandException(f"Unknown workload {args[0]!r}", code=404) from None
        return {"replicas": [state.to_dict() for state in states]}

    def _cmd_agent_classes(self, args: list) -> dict:
        """Tell how the agent classes in use are made.

        Args:
            args: Empty, or the name or identifier of one class.

        Raises:
            CommandException: 400 on malformed arguments, 404 on a class that is
                not in use, 409 on a name that several classes have.
        """
        # Imported here: it reads the agents, which import this package.
        from PyOrchestrate.core.orchestrator.agent_classes import (
            AmbiguousClassError,
            list_agent_classes,
        )

        if len(args) > 1 or (args and not isinstance(args[0], str)):
            raise CommandException("Usage: agent_classes [class_name]", code=400)
        try:
            return list_agent_classes(self.orchestrator, *args)
        except KeyError as error:
            raise CommandException(
                f"No agent class in use is called {args[0]!r}", code=404
            ) from error
        except AmbiguousClassError as error:
            raise CommandException(str(error), code=409) from error

    def _cmd_connections(self, args: list) -> dict:
        """Tell how the parts of the orchestrator are connected.

        Args:
            args: Empty.

        Raises:
            CommandException: 400 when there are arguments.
        """
        # Imported here: it reads the agents, which import this package.
        from PyOrchestrate.core.orchestrator.connections import list_connections

        if args:
            raise CommandException("connections takes no arguments", code=400)
        return list_connections(self.orchestrator)

    def _cmd_logs(self, args: list) -> dict:
        """Return what the agents wrote with their logger.

        Args:
            args: Empty, or the filters of ``read_logs``, as an object or as JSON.

        Raises:
            CommandException: 400 on filters that make no sense, 409 when the
                lines are collected by another orchestrator, 503 when they are not
                collected, as before the start.
        """
        filters = args[0] if args else {}
        if isinstance(filters, str):
            try:
                filters = json.loads(filters)
            except ValueError:
                filters = None
        if len(args) > 1 or not isinstance(filters, dict):
            raise CommandException("Usage: logs [filters], as a JSON object", 400)
        collector = self.orchestrator._log_collector
        if collector is None:
            code, reason = self.orchestrator._logs_refusal
            raise CommandException(reason, code)
        try:
            answer = read_logs(collector, filters)
        except ValueError as error:
            raise CommandException(str(error), 400) from error
        # The clock is read after the lines, so that none of them is ahead of it.
        return {
            **answer,
            "instance": self.orchestrator.instance_id,
            "now": time.time(),
        }

    def service_call(
        self, args: list, *, sender: str, received_at: float, reply: Reply
    ) -> ServiceCall:
        """Read the arguments of an ``invoke``.

        The command interface runs it: its answer comes later, through ``reply``.
        Side effects are allowed only when ``invoke-control`` is among the
        allowed commands.

        Args:
            args: ``[service, capability, arguments, timeout, replica]``, the last
                three optional. ``arguments`` is a dict; ``timeout`` the caller's
                budget in seconds, waiting included, or None for the time that the
                capability allows; ``replica`` the only agent that may answer.
            sender: Who sent the request, as it says.
            received_at: ``time.time()`` when the request reached the
                orchestrator: the budget is counted from it.
            reply: Where the outcome goes.

        Raises:
            CommandException: 403 when ``invoke`` is not allowed, 400 on malformed
                arguments.
        """
        self._require_allowed("invoke")
        service, capability = (*args, None, None)[:2]
        arguments = args[2] if len(args) > 2 else {}
        timeout, replica = (*args[3:], None, None)[:2]
        if not (
            len(args) <= 5
            and valid_name(service)
            and valid_name(capability)
            and isinstance(arguments, dict)
            and (replica is None or valid_name(replica))
        ):
            raise CommandException(
                "Usage: invoke <service> <capability> [arguments object] "
                "[timeout seconds] [replica]",
                code=400,
            )
        if timeout is not None and not valid_timeout(timeout):
            raise CommandException(
                f"Invalid timeout {timeout!r}: expected a number of seconds "
                f"greater than zero and up to {MAX_SERVICE_TIMEOUT:.0f}",
                code=400,
            )
        client = client_name(sender)
        return ServiceCall(
            service,
            capability,
            arguments,
            "invoke-control" in self.allowed_commands,
            reply,
            deadline=None if timeout is None else received_at + timeout,
            caller=Caller("client", client),
            owner=(client, service),
            replica=replica,
            source=_SOURCES.get(client, "other"),
            shown_args=json.dumps(arguments, default=str),
        )

    def _cmd_shutdown(
        self,
    ) -> dict:
        """Shutdown the orchestrator gracefully."""
        try:
            self.logger.info("Shutdown command received via CLI")

            # Signal the orchestrator to shutdown
            self.orchestrator.stop()

            return {
                "message": "Orchestrator shutdown initiated",
            }
        except Exception as e:
            raise CommandException(
                f"Failed to shutdown orchestrator: {str(e)}", code=500
            )

    def _cmd_history(
        self,
        args: list,
    ) -> dict:
        """Get event history with optional filtering.

        ``calls`` false leaves out the calls to the Services.

        Besides the events, the answer carries ``instance``, which changes when
        the orchestrator is restarted, and ``now``, its clock in seconds, the
        one of the events' ``t_wall``.
        """
        try:
            # Parse arguments (expecting a dict-like structure or individual params)
            if args and isinstance(args[0], str):
                try:
                    # Try to parse as JSON
                    params = json.loads(args[0])
                except (json.JSONDecodeError, ValueError):
                    # Fall back to simple parameter parsing
                    params = {}
            elif args and isinstance(args[0], dict):
                params = args[0]
            else:
                params = {}

            # Extract parameters with defaults
            last = int(params.get("last", 100))
            agent = params.get("agent")
            event_name = params.get("event_name")
            after_seq = (
                int(params.get("after_seq", 0)) if params.get("after_seq") else None
            )

            calls = params.get("calls", True)
            if not isinstance(calls, bool):
                raise CommandException("'calls' must be true or false", code=400)

            # Get events from the event store
            events: List[EventRecord] = self.orchestrator.event_bus.event_store.last(
                n=last,
                agent=agent,
                event_name=event_name,
                after_seq=after_seq,
                calls=calls,
            )

            # Convert EventRecord namedtuples to dictionaries for JSON serialization
            events_data = [event.to_dict() for event in events]

            return {
                "events": events_data,
                "count": len(events_data),
                "filters": {
                    "last": last,
                    "agent": agent,
                    "event_name": event_name,
                    "after_seq": after_seq,
                    "calls": calls,
                },
                "capacity_info": self.orchestrator.event_bus.event_store.get_capacity_info(),
                "instance": self.orchestrator.instance_id,
                # Read after the events, so that none of them is ahead of it.
                "now": time.time(),
            }

        except CommandException:
            raise
        except Exception as e:
            raise CommandException(f"Failed to get event history: {str(e)}", code=500)

    def _cmd_history_stats(
        self,
        args: list,
    ) -> dict:
        """Get aggregated event statistics."""
        try:
            # Parse arguments
            if args and isinstance(args[0], str):
                try:
                    params = json.loads(args[0])
                except (json.JSONDecodeError, ValueError):
                    params = {}
            elif args and isinstance(args[0], dict):
                params = args[0]
            else:
                params = {}

            agent = params.get("agent")

            # Get statistics from the event store
            stats = self.orchestrator.event_bus.event_store.stats(agent=agent)
            capacity_info = self.orchestrator.event_bus.event_store.get_capacity_info()

            return {
                "statistics": stats,
                "capacity_info": capacity_info,
                "agent_filter": agent,
                "timestamp": datetime.now().isoformat(),
            }

        except Exception as e:
            raise CommandException(
                f"Failed to get event statistics: {str(e)}", code=500
            )

    def _cmd_allowed_commands(
        self,
    ) -> dict:
        """List allowed commands for this orchestrator instance."""
        try:
            return {
                "version": __version__,
                "allowed_commands": sorted(list(self.allowed_commands)),
                "total_available_commands": sorted(
                    list(CommandPermissions.ALL_COMMANDS)
                ),
                "restrictions_active": len(self.allowed_commands)
                < len(CommandPermissions.ALL_COMMANDS),
                "restricted_commands": sorted(
                    list(CommandPermissions.ALL_COMMANDS - self.allowed_commands)
                ),
            }
        except Exception as e:
            raise CommandException(
                f"Failed to get allowed commands: {str(e)}", code=500
            )
