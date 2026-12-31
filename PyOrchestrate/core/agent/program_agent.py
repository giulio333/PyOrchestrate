"""An agent that runs a program not written in Python."""

from abc import abstractmethod, ABC
import multiprocessing
import signal
import threading
from typing import final

from PyOrchestrate.core.agent.base_agent import BaseAgent
from PyOrchestrate.core.agent.running_program import RunningProgram

_STOP_TIMEOUT = 10.0
"""The time to stop of an agent without an orchestrator, which gives it otherwise."""
_KILL_TIMEOUT = 1.0
"""Seconds to wait for a program that was killed: it takes a moment, or never."""


class ProgramAgent(BaseAgent):
    """
    ProgramAgent class.

    This class runs a program that is not written in Python, and ends with it: the
    program becomes a Job or a Deployment, with attempts, dependencies, logs and a
    stop.

    What the program prints, on standard output and standard error, goes line by line
    to `self.logger`, at level `INFO`. It gets no input. An exit code other than 0
    fails the attempt.

    Notes:
        Derived classes must implement the `command` method, which says what to run.
        `setup`, `on_stop` and `on_close` work as in every agent.

        The program and what it starts share a process group. A stop sends `SIGTERM`
        to all of them, then `SIGKILL` to who is still there after half of
        `Orchestrator.Config.agent_stop_timeout`. What the program leaves running when
        it ends by itself is ended in the same way.

        On Windows there are no such groups: a stop ends the program at once, and what
        it started ends with the process of the agent. For an agent in a thread, it
        goes on.

    Examples:
        ```python
        class Ping(ProgramProcessAgent):
            class Config(ProgramProcessAgent.Config):
                host: str = "127.0.0.1"
                count: int = 3

            config: Config

            def command(self) -> list[str]:
                return ["ping", "-c", str(self.config.count), self.config.host]
        ```
    """

    @abstractmethod
    def command(self) -> list[str]:
        """
        @abstractmethod

        Return the program to run and its arguments.

        It is called once for each attempt, after `setup`. No shell reads it, so an
        argument needs no quotes, and `|`, `>` or `*` have no special meaning.

        Warnings:
            Do not take the program itself from `config`: who writes a manifest can
            set every plain field, and could then run anything.

        Returns:
            The program, by name or path, then one string for each argument.
        """
        # Not a bare docstring: see `LoopingAgent.cycle`.
        return []

    @final
    def execute(self) -> None:
        """
        @final

        Run the program until it ends, or until the agent is asked to stop.

        Warnings:
            Do not override this method.

        Raises:
            TypeError: If `command` does not return a list.
            RuntimeError: If the program cannot start, or ends with an exit code other
                than 0 and no stop was asked for.
        """
        super().execute()
        command = self.command()
        if not command or isinstance(command, (str, bytes)):
            raise TypeError(
                "command() must return a list: the program, then its arguments"
            )
        if self.stopping:
            return
        code = self._pyorchestrate_run_program(command)
        if code == 0:
            self._execution_completed = True
        elif code is not None and not self.stopping:
            raise RuntimeError(f"the program ended with exit code {_named(code)}")

    def _pyorchestrate_run_program(self, command: list[str]) -> int | None:
        """Run the program, and return its exit code if it ended by itself."""
        stop = self.control_events.stop_event
        stop_timeout = self._pyorchestrate_stop_timeout or _STOP_TIMEOUT
        # It can be spent twice, and leave something for `on_close`.
        moment = min(5.0, stop_timeout / 10)
        program = RunningProgram()
        with program.ended_with_its_agent():
            try:
                pid = program.start(command, self.logger.info)
                # Never the arguments: one may be a secret.
                self.logger.debug(f"Started {command[0]!r}, pid {pid}.")
                code = program.wait(stop)
                if code is not None:
                    # What it started may be about to end too, with a last line.
                    program.wait_over(moment)
                return code
            except OSError as error:
                raise RuntimeError(f"the program cannot start: {error}") from error
            finally:
                self._pyorchestrate_end_program(program, stop_timeout / 2)
                program.finish_output(stop, moment)

    def _pyorchestrate_end_program(self, program: RunningProgram, limit: float) -> None:
        if program.end(limit):
            return
        self.logger.warning(f"The program did not end in {limit:g} s: killed")
        if not program.kill(_KILL_TIMEOUT):
            self.logger.error("The program is still running: it could not be killed")


def _named(code: int) -> str:
    """Return an exit code, with the name of the signal that a negative one stands for."""
    try:
        return f"{code} ({signal.Signals(-code).name})"
    except ValueError:
        return str(code)


class ProgramProcessAgent(ProgramAgent, multiprocessing.Process, ABC):
    """
    ProgramProcessAgent class.

    Runs a program from a process of its own. If the orchestrator is killed, the
    program is ended.
    """

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new ProgramProcessAgent.

        Args:
            name (str): The agent's name. Defaults to None.
        """
        multiprocessing.Process.__init__(self, name=name)
        ProgramAgent.__init__(self, name=name, a_type="process", **kwargs)


class ProgramThreadAgent(ProgramAgent, threading.Thread, ABC):
    """
    ProgramThreadAgent class.

    Runs a program from a thread of the orchestrator. If the orchestrator is killed,
    the program goes on, with nobody to stop it.
    """

    def __init__(self, name: str | None = None, **kwargs):
        """
        Initialize a new ProgramThreadAgent.

        Args:
            name (str): The agent's name. Defaults to None.
        """
        threading.Thread.__init__(self, name=name, daemon=False)
        ProgramAgent.__init__(self, name=name, a_type="thread", **kwargs)
