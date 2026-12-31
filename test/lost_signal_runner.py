"""End an agent with a signal that Python does not notice: see test_program_agent.py.

In a process forked by a thread that is not the main one, as the orchestrator does,
Python 3.13 and 3.14 only take note of a signal that arrives while bytecode runs. This
program forks one, sends it a SIGTERM at such a time, and prints how it ended.
"""

import os
import signal
import sys
import threading
import time

from PyOrchestrate.core.agent.running_program import RunningProgram

PATIENCE = 8.0
"""Seconds after which who is still there has lost the signal."""


def until_a_signal(ready: int) -> None:
    """Run bytecode until a signal has arrived, whatever Python does with it."""
    arrived, wakeup = os.pipe()
    for end in (arrived, wakeup):
        os.set_blocking(end, False)
    signal.set_wakeup_fd(wakeup)
    os.write(ready, b"r")
    while True:
        try:
            os.read(arrived, 1)
        except BlockingIOError:
            continue
        signal.set_wakeup_fd(-1)
        return


def agent(moment: str, folder: str, ready: int) -> None:
    """Do what a process agent does with its program, up to a moment."""
    program, stop = RunningProgram(), threading.Event()
    prints_only = moment.startswith("finish")
    code = "print(1)" if prints_only else "import time; time.sleep(600)"
    command = [sys.executable, "-I", "-c", code, folder]

    def say(line: str) -> None:
        time.sleep(600)  # A log that is stuck, so the output is never finished.

    with program.ended_with_its_agent():
        if moment == "start":
            until_a_signal(ready)
        program.start(command, say)
        if prints_only:
            program.wait(stop)
        if moment not in ("start", "after"):
            until_a_signal(ready)
        if moment == "wait":
            program.wait(stop)
        elif moment == "wait_over":
            program.wait_over(600)
        elif moment == "finish":
            program.finish_output(stop, 600)
        elif moment == "finish after a stop":
            stop.set()
            program.finish_output(stop, 600)
        elif moment == "after":
            program.kill(5)
        elif moment == "start":
            time.sleep(600)
    if moment == "after":
        until_a_signal(ready)  # As in on_close(): nothing of ours is there any more.
    time.sleep(600)


def main(moment: str, folder: str) -> None:
    ready, tell = os.pipe()
    child = os.fork()
    if child == 0:
        try:
            agent(moment, folder, tell)
        finally:
            os._exit(1)
    os.read(ready, 1)
    os.kill(child, signal.SIGTERM)
    limit = time.monotonic() + PATIENCE
    while time.monotonic() < limit:
        ended, status = os.waitpid(child, os.WNOHANG)
        if ended:
            print("ended with", os.waitstatus_to_exitcode(status))
            return
        time.sleep(0.02)
    os.kill(child, signal.SIGKILL)
    os.waitpid(child, 0)
    print("the signal was lost")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    forking = threading.Thread(target=main, args=sys.argv[1:])
    forking.start()
    forking.join()
