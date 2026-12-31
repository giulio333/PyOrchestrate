"""Agents that run a program not written in Python: here, for once, Python itself."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
import multiprocessing
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

from loguru import logger
import psutil
import pytest

from PyOrchestrate import (
    AgentTemplate,
    JobSpec,
    Orchestrator,
    OutcomeKind,
    WorkloadSnapshot,
)
from PyOrchestrate.agent import ProgramThreadAgent
from PyOrchestrate.core.agent.running_program import RunningProgram, is_alive
from PyOrchestrate.core.attempt import AttemptOutcome
from PyOrchestrate.core.logs.line import TEXT_LIMIT
from PyOrchestrate.core.logs.store import LogQuery
from test.processes import KILL, WINDOWS, end_group, needs_groups, needs_signals
from test.program_agent_runner import WAIT, RunsInProcess, RunsInThread
from test.test_agent_classes_command import running
from test.test_agent_logs import messages
from test.test_workload_lifecycle import wait_for

pytestmark = pytest.mark.slow

RUNNER = Path(__file__).with_name("program_agent_runner.py")
METHODS = [
    method
    for method in ("spawn", "fork", "forkserver")
    if method in multiprocessing.get_all_start_methods()
]

both = pytest.mark.parametrize(
    "agent",
    [
        pytest.param(RunsInProcess, id="process"),
        pytest.param(RunsInThread, id="thread"),
    ],
)


class Programs:
    """The programs of a test, with the processes they start."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def job(self, agent: type, code: str, **options: object) -> JobSpec:
        config = getattr(agent, "Config")(code=code, folder=str(self.folder))
        return JobSpec("job", AgentTemplate(agent, config), **options)

    def told(self, what: str) -> bool:
        return (self.folder / what).exists()

    def started(self) -> int:
        return len(list(self.folder.glob("pid-*")))

    def alive(self) -> list[psutil.Process]:
        found = []
        for process in psutil.process_iter():
            # Any process of the computer may end while it is looked at: on macOS
            # psutil then raises a SystemError.
            with suppress(psutil.Error, SystemError):
                # By an argument: one may not have said its pid yet.
                ours = str(self.folder) in process.cmdline()
                if ours and process.status() != psutil.STATUS_ZOMBIE:
                    found.append(process)
        return found

    def check_none_is_left(self) -> None:
        # For some milliseconds macOS still shows a process that is ending.
        wait_for(lambda: not self.alive())


@pytest.fixture
def programs(tmp_path: Path) -> Iterator[Programs]:
    """The programs of the test, none of which may outlive it."""
    running_programs = Programs(tmp_path)
    try:
        yield running_programs
        running_programs.check_none_is_left()
    finally:
        for process in running_programs.alive():
            process.kill()


@pytest.fixture
def engine(programs: Programs) -> Iterator[Orchestrator]:
    # Half a minute before a program is ended by force: no test waits for it.
    with running(agent_stop_timeout=60) as orchestrator:
        yield orchestrator


def end_of(engine: Orchestrator) -> WorkloadSnapshot:
    wait_for(lambda: engine.workload("job").result is not None, 20)
    return engine.workload("job")


def printed(engine: Orchestrator) -> list[str]:
    """What the program printed: the framework writes at another level."""
    query = LogQuery(agent="job", min_level_no=20)
    assert engine._log_collector is not None
    return [
        line.message
        for _, line in engine._log_collector.store.read(query).lines
        if line.level == "INFO"
    ]


@both
def test_a_program_that_ends_well_is_a_success(engine, programs, agent):
    engine.apply(
        programs.job(agent, "print('{one}'); print('<red>two', file=sys.stderr)")
    )

    job = end_of(engine)

    assert (job.result, job.reason) == (OutcomeKind.SUCCEEDED, None)
    assert printed(engine) == ["{one}", "<red>two"]


@both
def test_an_exit_code_fails_the_attempt_and_the_job_tries_again(
    engine, programs, agent
):
    engine.apply(programs.job(agent, "sys.exit(3)", max_attempts=2))

    job = end_of(engine)

    assert job.result is OutcomeKind.FAILED
    assert job.reason == "RuntimeError: the program ended with exit code 3"
    assert programs.started() == 2


@both
def test_a_stop_ends_the_program_and_is_no_failure(engine, programs, agent):
    engine.apply(programs.job(agent, WAIT))
    wait_for(lambda: programs.told("waiting"))

    engine.cancel("job")

    job = end_of(engine)
    assert (job.result, job.reason) == (OutcomeKind.CANCELLED, None)
    programs.check_none_is_left()


@both
def test_the_hooks_run_around_the_program(engine, programs, agent):
    hooked = {RunsInProcess: HooksInProcess, RunsInThread: HooksInThread}[agent]
    engine.apply(programs.job(hooked, WAIT))
    wait_for(lambda: programs.told("waiting"))

    engine.cancel("job")

    assert end_of(engine).result is OutcomeKind.CANCELLED
    said = [line for line in messages(engine) if line.startswith("hook")]
    # A process agent says nothing from on_stop(): it runs in the orchestrator.
    stop = ["hook: on_stop"] if agent is RunsInThread else []
    assert said == ["hook: setup, programs: 0", *stop, "hook: on_close, programs: 0"]


class Hooks:
    """Calls the template, and counts the programs that run at that moment."""

    def _alive(self) -> int:
        return len(Programs(Path(self.config.folder)).alive())  # type: ignore

    def setup(self) -> None:
        super().setup()  # type: ignore[misc]
        self.logger.info(f"hook: setup, programs: {self._alive()}")  # type: ignore

    def on_stop(self) -> None:
        super().on_stop()  # type: ignore[misc]
        if self.a_type == "thread":  # type: ignore[attr-defined]
            self.logger.info("hook: on_stop")  # type: ignore[attr-defined]

    def on_close(self) -> None:
        self.logger.info(f"hook: on_close, programs: {self._alive()}")  # type: ignore
        super().on_close()  # type: ignore[misc]


class HooksInProcess(Hooks, RunsInProcess):
    pass


class HooksInThread(Hooks, RunsInThread):
    pass


def test_a_program_that_does_not_exist_says_so(engine, programs):
    engine.apply(JobSpec("job", RunsNothing))

    job = end_of(engine)

    assert job.result is OutcomeKind.FAILED
    why = "[Errno 2] No such file or directory: 'no-such-program'"
    if WINDOWS:
        why = "[WinError 2] The system cannot find the file specified"
    assert job.reason == f"RuntimeError: the program cannot start: {why}"


class RunsNothing(ProgramThreadAgent):
    def command(self) -> list[str]:
        return ["no-such-program", "--password", "secret"]


@pytest.mark.parametrize("command", ["ping -c 3 host", [], None])
def test_a_command_that_is_not_a_list_says_so(engine, command):
    class Wrong(ProgramThreadAgent):
        def command(self) -> list[str]:
            return command

    engine.apply(JobSpec("job", Wrong))

    assert end_of(engine).reason == (
        "TypeError: command() must return a list: the program, then its arguments"
    )


@needs_signals
def test_a_signal_that_ends_the_program_has_its_name(engine, programs):
    code = "os.kill(os.getpid(), signal.SIGKILL)"
    engine.apply(programs.job(RunsInThread, code))

    assert end_of(engine).reason == (
        "RuntimeError: the program ended with exit code -9 (SIGKILL)"
    )


def test_output_that_is_not_utf_8_does_not_stop_the_program(engine, programs):
    code = "sys.stdout.buffer.write(b'caff\\xe8\\ncaff\\xc3\\xa8\\n')"
    engine.apply(programs.job(RunsInThread, code))

    assert end_of(engine).result is OutcomeKind.SUCCEEDED
    assert printed(engine) == ["caff\N{REPLACEMENT CHARACTER}", "caffè"]


def test_a_last_line_without_a_newline_is_there(engine, programs):
    engine.apply(programs.job(RunsInThread, "print('one\\ntwo', end='')"))

    assert end_of(engine).result is OutcomeKind.SUCCEEDED
    assert printed(engine) == ["one", "two"]


def test_progress_on_the_same_line_is_shown_step_by_step(engine, programs):
    code = "print('10%\\r20%\\rdone'); " + WAIT
    engine.apply(programs.job(RunsInThread, code))

    wait_for(lambda: printed(engine) == ["10%", "20%", "done"])


def test_a_line_that_never_ends_is_shown_in_parts(engine, programs):
    code = f"sys.stdout.write('x' * {3 * TEXT_LIMIT}); sys.stdout.flush(); {WAIT}"
    engine.apply(programs.job(RunsInThread, code))

    wait_for(lambda: printed(engine) == ["x" * TEXT_LIMIT] * 3)


def test_every_line_of_a_long_output_is_logged(programs):
    code = "for n in range(20_000): print(n)"
    code = f"sys.stdout.reconfigure(line_buffering=False)\n{code}"
    with running(logs_lines_per_agent=30_000) as engine:
        engine.apply(programs.job(RunsInThread, code))

        assert end_of(engine).result is OutcomeKind.SUCCEEDED
        assert engine._log_collector is not None
        page = engine._log_collector.store.read(LogQuery(agent="job", limit=30_000))
        numbers = [line.message for _, line in page.lines if line.message.isdigit()]
        assert numbers == [str(n) for n in range(20_000)]


def lines_read(stop: threading.Event, limit: float) -> list[str]:
    """What a slow log has got of 500 lines, when the wait for the output ends."""
    heard: list[str] = []

    def say(line: str) -> None:
        time.sleep(0.002)
        heard.append(line)

    program = RunningProgram()
    code = "for n in range(500): print(n)"
    program.start([sys.executable, "-I", "-c", code], say)
    assert program.wait(threading.Event()) == 0
    program.finish_output(stop, limit)
    return heard


def test_a_slow_log_loses_no_line_of_a_program_that_has_ended():
    assert len(lines_read(threading.Event(), 0)) == 500


def test_a_slow_log_does_not_hold_up_a_stop():
    stopped = threading.Event()
    stopped.set()

    assert len(lines_read(stopped, 0.01)) < 500


def test_blank_lines_are_as_the_program_printed_them(engine, programs):
    engine.apply(programs.job(RunsInThread, "print('one\\n\\n\\ntwo\\n')"))

    assert end_of(engine).result is OutcomeKind.SUCCEEDED
    assert printed(engine) == ["one", "", "", "two", ""]


@both
def test_a_program_that_reads_its_input_finds_none(engine, programs, agent):
    engine.apply(programs.job(agent, "print(repr(sys.stdin.read()))"))

    assert end_of(engine).result is OutcomeKind.SUCCEEDED
    assert printed(engine) == ["''"]


IGNORE = "signal.signal(signal.SIGTERM, signal.SIG_IGN)"
_DEAF = f"{IGNORE}; tell('child'); time.sleep(600)"
DEAF_CHILD = f"start({_DEAF!r})"


@needs_signals
@both
def test_a_program_that_ignores_the_stop_is_killed_with_its_child(programs, agent):
    code = f"{IGNORE}; {DEAF_CHILD}; {WAIT}"
    with running(agent_stop_timeout=2) as engine:
        engine.apply(programs.job(agent, code))
        wait_for(lambda: programs.told("child") and programs.told("waiting"))

        engine.cancel("job")

        assert end_of(engine).result is OutcomeKind.CANCELLED
        programs.check_none_is_left()
        assert "The program did not end in 1 s: killed" in messages(engine)


@needs_groups
def test_a_child_that_ignores_the_stop_is_killed_too(programs):
    code = f"{DEAF_CHILD}; {WAIT}"
    with running(agent_stop_timeout=2) as engine:
        engine.apply(programs.job(RunsInThread, code))
        wait_for(lambda: programs.told("child") and programs.told("waiting"))

        engine.cancel("job")

        assert end_of(engine).result is OutcomeKind.CANCELLED
        programs.check_none_is_left()


@needs_groups
def test_a_child_has_the_time_to_end_after_its_program(engine, programs):
    child = """
def tidy(*_):
    while os.getppid() == parent:
        time.sleep(0.01)
    tell('tidy')
    sys.exit()

parent = os.getppid()
signal.signal(signal.SIGTERM, tidy)
tell('child')
time.sleep(600)
"""
    engine.apply(programs.job(RunsInThread, f"start({child!r}); {WAIT}"))
    wait_for(lambda: programs.told("child") and programs.told("waiting"))

    engine.cancel("job")

    assert end_of(engine).result is OutcomeKind.CANCELLED
    assert programs.told("tidy")


@pytest.mark.parametrize(
    "agent",
    [
        pytest.param(RunsInProcess, id="process"),
        pytest.param(RunsInThread, id="thread", marks=needs_groups),
    ],
)
def test_what_a_program_leaves_running_ends_with_it(engine, programs, agent):
    code = f"start({WAIT!r})\nwhile not (folder / 'waiting').exists(): time.sleep(0.01)"
    engine.apply(programs.job(agent, code))

    assert end_of(engine).result is OutcomeKind.SUCCEEDED
    programs.check_none_is_left()


@needs_groups
def test_the_last_words_of_a_child_are_logged(engine, programs):
    child = """
parent = os.getppid()
tell('child')
while os.getppid() == parent:
    time.sleep(0.01)
time.sleep(0.5)
print('last words')
"""
    code = f"start({child!r})\nwhile not (folder / 'child').exists(): time.sleep(0.01)"
    engine.apply(programs.job(RunsInThread, code))

    assert end_of(engine).result is OutcomeKind.SUCCEEDED
    assert printed(engine) == ["last words"]


@both
def test_a_child_that_left_the_group_does_not_hold_the_agent(programs, agent):
    child = """
tell('child')
while not (folder / 'speak').exists():
    time.sleep(0.01)
print('too late')
tell('spoken')
"""
    leaving = "start_new_session=True"
    if WINDOWS and agent is RunsInProcess:
        # A program of a thread has no job to leave, and Windows may refuse the flag.
        leaving = "creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB"
    code = f"""
start({child!r}, {leaving})
while not (folder / 'child').exists(): time.sleep(0.01)
"""
    heard: list[str] = []
    sink = logger.add(heard.append, format="{message}")
    try:
        with running(agent_stop_timeout=2) as engine:
            engine.apply(programs.job(agent, code))

            assert end_of(engine).result is OutcomeKind.SUCCEEDED
            assert len(programs.alive()) == 1  # It wanted to stay: so it does.
            (programs.folder / "speak").touch()
            programs.check_none_is_left()
    finally:
        logger.remove(sink)
    assert "too late\n" not in heard


class NeverStarts(ProgramThreadAgent):
    """Gets its stop while it is deciding what to run."""

    def command(self) -> list[str]:
        self.wait_for_stop()
        return ["no-such-program"]  # A failure, if anybody tries to start it.


def test_a_stop_before_the_program_starts_does_not_start_it(engine):
    engine.apply(JobSpec("job", NeverStarts))
    wait_for(lambda: engine.workload("job").active == 1)

    engine.cancel("job")

    job = end_of(engine)
    assert (job.result, job.reason) == (OutcomeKind.CANCELLED, None)


class Outcomes(list[AttemptOutcome]):
    """Takes the outcome of an agent, as the orchestrator does."""

    publish = list.append

    def close(self) -> None:
        pass


@needs_groups
@pytest.mark.parametrize(
    "code, expected", [(0, OutcomeKind.SUCCEEDED), (3, OutcomeKind.CANCELLED)]
)
def test_a_stop_after_the_program_has_ended(programs, code, expected):
    deaf = f"{IGNORE}; {WAIT}"
    leaves = f"start({deaf!r})"
    waits = "while not (folder / 'waiting').exists(): time.sleep(0.01)"
    config = RunsInThread.Config(
        code=f"{leaves}\n{waits}\nsys.exit({code})", folder=str(programs.folder)
    )
    outcomes = Outcomes()
    agent = RunsInThread("job", config=config, outcome_writer=outcomes)
    agent._pyorchestrate_stop_timeout = 60
    agent.start()
    # The agent goes on, until what the program left running has ended too.
    wait_for(lambda: programs.told("waiting") and len(programs.alive()) == 1)
    time.sleep(0.5)

    agent.stop()
    programs.alive()[0].kill()

    agent.join(20)
    assert [outcome.kind for outcome in outcomes] == [expected]


@pytest.mark.parametrize("delay", [0.0, 0.001, 0.003, 0.01, 0.03])
def test_a_stop_while_the_program_starts_ends_it(programs, delay):
    config = RunsInThread.Config(code=WAIT, folder=str(programs.folder))
    agent = RunsInThread("job", config=config)
    agent.start()
    time.sleep(delay)

    agent.stop()

    agent.join(10)
    assert not agent.is_alive()
    programs.check_none_is_left()


@pytest.mark.parametrize("before", ["", f"{IGNORE}; "], ids=["obeys", "ignores"])
def test_the_program_of_a_terminated_agent_ends_too(engine, programs, before):
    engine.apply(programs.job(RunsInProcess, before + WAIT))
    wait_for(lambda: programs.told("waiting"))

    assert engine.shutdown(timeout=0) == []

    programs.check_none_is_left()


@pytest.mark.skipif(not WINDOWS, reason="elsewhere the program goes on")
def test_a_killed_agent_takes_its_program_and_the_children_with_it(engine, programs):
    child = "tell('child'); time.sleep(600)"
    engine.apply(programs.job(RunsInProcess, f"start({child!r}); {WAIT}"))
    wait_for(lambda: programs.told("waiting") and programs.told("child"))

    engine.memory.get_agent("job").instance.kill()

    programs.check_none_is_left()


@pytest.mark.skipif("fork" not in METHODS, reason="needs a fork")
@pytest.mark.parametrize(
    "moment",
    ["start", "wait", "wait_over", "finish", "finish after a stop", "leave", "after"],
)
def test_a_signal_that_python_does_not_notice_is_not_lost(programs, moment):
    runner = Path(__file__).with_name("lost_signal_runner.py")
    ended = subprocess.run(
        [sys.executable, "-W", "ignore", str(runner), moment, str(programs.folder)],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert (ended.stdout, ended.stderr) == (f"ended with {-signal.SIGTERM}\n", "")


@needs_signals
def test_a_termination_while_the_program_starts_ends_it(programs):
    received: list[int] = []
    before = signal.signal(signal.SIGTERM, lambda number, _: received.append(number))
    try:
        ours, program = signal.getsignal(signal.SIGTERM), RunningProgram()
        with program.ended_with_its_agent():
            # Before there is a program: the signal waits for it.
            os.kill(os.getpid(), signal.SIGTERM)
            assert received == []

            sleep = "import time; time.sleep(600)"
            program.start([sys.executable, "-c", sleep, str(programs.folder)], print)

            assert program.is_over
        # Then it does what it would have done without us, once.
        assert received == [signal.SIGTERM]
        assert signal.getsignal(signal.SIGTERM) is ours
    finally:
        signal.signal(signal.SIGTERM, before)


def test_the_program_of_a_thread_ends_after_a_shutdown_that_does_not_wait(programs):
    with running(agent_stop_timeout=2) as engine:
        engine.apply(programs.job(RunsInThread, f"{IGNORE}; {WAIT}"))
        wait_for(lambda: programs.told("waiting"))

        engine.shutdown(timeout=0)

    programs.check_none_is_left()


@contextmanager
def orchestrator_of(programs: Programs, method: str, agent: str) -> Iterator[int]:
    """Run an orchestrator in a process of its own, until its program works."""
    command = [sys.executable, str(RUNNER), method, agent, str(programs.folder)]
    with open(programs.folder / "output", "w") as output:
        process = subprocess.Popen(
            command,
            cwd=programs.folder,
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=output,
            start_new_session=True,
        )
    try:
        wait_for(lambda: programs.told("waiting"), 60)
        yield process.pid
    finally:
        end_group(process)
        process.communicate()


@pytest.mark.parametrize("method", METHODS)
def test_a_killed_orchestrator_takes_the_program_of_a_process_with_it(programs, method):
    with orchestrator_of(programs, method, "process") as pid:
        os.kill(pid, KILL)

        # Before the half of the stop timeout after which it would be killed.
        programs.check_none_is_left()


@needs_signals
@pytest.mark.parametrize("name", ["SIGHUP", "SIGTERM"])
def test_a_signal_to_everybody_ends_the_program_too(programs, name):
    """As a terminal that closes does, or systemd when it stops a unit."""
    with orchestrator_of(programs, METHODS[0], "process") as pid:
        os.killpg(pid, signal.Signals[name])

        programs.check_none_is_left()


def test_a_killed_orchestrator_leaves_the_program_of_a_thread(programs):
    """What the page of the agent warns of."""
    with orchestrator_of(programs, METHODS[0], "thread") as pid:
        os.kill(pid, KILL)
        wait_for(lambda: len(programs.alive()) == 1)

        time.sleep(2)  # The program of a process would have ended by now.
        (program,) = programs.alive()
        program.kill()


@needs_groups
def test_a_group_of_which_nobody_has_waited_for_the_end_is_over():
    ended = subprocess.Popen([sys.executable, "-c", ""], start_new_session=True)
    try:
        wait_for(lambda: psutil.Process(ended.pid).status() == psutil.STATUS_ZOMBIE)
        assert not is_alive(ended.pid)
    finally:
        ended.wait()
