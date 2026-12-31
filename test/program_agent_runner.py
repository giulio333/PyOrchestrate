"""Agents that run Python as if it were any other program: see test_program_agent.py.

Run as a program, it is an orchestrator that is about to be killed.
"""

import multiprocessing
import signal
import sys

from PyOrchestrate import AgentTemplate, DeploymentSpec, Orchestrator, RunMode
from PyOrchestrate.agent import ProgramProcessAgent, ProgramThreadAgent

# What every program of these tests starts with. It says what happens to it with a
# file, which appears with its text already inside.
PRELUDE = """
import os, signal, subprocess, sys, time
from pathlib import Path

folder = Path(sys.argv[1])

def tell(what, text=""):
    part = folder / f"{what}.{os.getpid()}"
    part.write_text(text)
    part.rename(folder / what)

def start(code, **options):
    prelude, mark, _ = sys.orig_argv[-2].partition("\\n# ---\\n")
    code = prelude + mark + code
    return subprocess.Popen([*sys.orig_argv[:-2], code, sys.argv[1]], **options)

tell(f"pid-{os.getpid()}")
# ---
"""
WAIT = "tell('waiting'); time.sleep(600)"


class RunsInProcess(ProgramProcessAgent):
    class Config(ProgramProcessAgent.Config):
        code: str = ""
        folder: str = ""

    config: Config

    def command(self) -> list[str]:
        code = PRELUDE + self.config.code
        return [sys.executable, "-I", "-u", "-c", code, self.config.folder]


class RunsInThread(ProgramThreadAgent):
    class Config(ProgramThreadAgent.Config):
        code: str = ""
        folder: str = ""

    config: Config

    def command(self) -> list[str]:
        code = PRELUDE + self.config.code
        return [sys.executable, "-I", "-u", "-c", code, self.config.folder]


def main(method: str, flavour: str, folder: str) -> None:
    if sys.platform != "win32":
        for number in (signal.SIGTERM, signal.SIGHUP):  # Ignored under nohup.
            signal.signal(number, signal.SIG_DFL)
    multiprocessing.set_start_method(method)
    agent = {"process": RunsInProcess, "thread": RunsInThread}[flavour]
    config = Orchestrator.Config(
        run_mode=RunMode.DAEMON, enable_command_interface=False, agent_stop_timeout=20
    )
    orchestrator = Orchestrator(config)
    orchestrator.start()
    # Its own input is open, and nobody writes there.
    template = AgentTemplate(
        agent, agent.Config(code=f"sys.stdin.read(); {WAIT}", folder=folder)
    )
    orchestrator.apply(DeploymentSpec("program", template, 1))
    orchestrator.join()


if __name__ == "__main__":
    main(*sys.argv[1:])
