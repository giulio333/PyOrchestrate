"""What a workload waits for before it starts, over real orchestrators."""

from collections.abc import Callable, Iterator
from threading import Event

import pytest

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
    ServiceSpec,
    UnmetDependency,
)
from PyOrchestrate.agent import (
    BaseThreadAgent,
    NonRecoverableException,
    PoolThreadAgent,
    capability,
)
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.workloads.dependencies import find_cycle
from PyOrchestrate.core.workloads.spec import prepare_spec
from test.test_workload_lifecycle import Failing, Finite, wait_for


class Server(BaseThreadAgent):
    """Ready only when it is let, and running until it is stopped or crashes."""

    let: Event
    crash: Event

    def setup(self) -> None:
        super().setup()
        while not self.let.wait(0.02):
            if self.control_events.stop_event.is_set():
                return

    def execute(self) -> None:
        super().execute()
        while not self.control_events.stop_event.wait(0.02):
            if self.crash.is_set():
                self.crash.clear()
                raise RuntimeError("crashed")

    @capability(description="Answers.")
    def ping(self) -> str:
        return "pong"


def server(ready: bool = True) -> type[Server]:
    """A server of its own for each use, so that tests do not share the events."""

    class Own(Server):
        let = Event()
        crash = Event()

    if ready:
        Own.let.set()
    return Own


class Flaky(BaseThreadAgent):
    """Fails at once for good until it is mended."""

    mended: Event

    def execute(self) -> None:
        super().execute()
        if not self.mended.is_set():
            raise NonRecoverableException("broken")


def flaky() -> type[Flaky]:
    class Own(Flaky):
        mended = Event()

    return Own


@pytest.fixture
def start() -> Iterator[Callable[..., Orchestrator]]:
    engines = []

    def start(**config) -> Orchestrator:
        settings = {"run_mode": RunMode.DAEMON, "max_workers": 4, **config}
        engine = Orchestrator(
            Orchestrator.Config(enable_command_interface=False, **settings)
        )
        engines.append(engine)
        engine.start()
        return engine

    yield start
    for engine in engines:
        engine.shutdown()


@pytest.fixture
def engine(start) -> Orchestrator:
    return start()


def waits(engine: Orchestrator, name: str) -> dict[str, str]:
    return {item.name: item.reason for item in engine.workload(name).waiting_for}


def test_a_replica_starts_once_its_dependency_is_ready(engine):
    db = server(ready=False)

    class Api(BaseThreadAgent):
        answers: list[str] = []

        def setup(self) -> None:
            super().setup()
            self.answers.append(self.call_service("db", "ping", {}))

        def execute(self) -> None:
            super().execute()
            self.control_events.stop_event.wait(8)

    engine.apply_service(ServiceSpec("db", "db"))
    # The order does not matter.
    waiting = engine.apply(DeploymentSpec("api", Api, 1, depends_on=["db"]))
    assert waiting.waiting_for == (UnmetDependency("db", "does not exist"),)
    engine.apply(DeploymentSpec("db", db, 1))
    wait_for(lambda: engine.workload("db").active)
    assert waits(engine, "api") == {"db": "is not ready"}
    assert engine.workload("api").attempts_started == 0

    db.let.set()

    wait_for(lambda: engine.workload("api").ready)
    assert Api.answers == ["pong"]
    api = engine.workload("api")
    assert (api.attempts_started, api.reason, api.waiting_for) == (1, None, ())
    assert api.depends_on == ("db",)


def test_a_job_is_there_from_its_first_success_on(engine):
    migrate, api = flaky(), server()
    migrate.mended.set()
    engine.apply(DeploymentSpec("api", api, 1, depends_on=["migrate"]))
    engine.apply(JobSpec("migrate", migrate, start="manual"))
    assert waits(engine, "api") == {"migrate": "has not been run"}
    engine.run_job("migrate")
    wait_for(lambda: engine.workload("api").ready)

    # A later failure must not keep a crashed replica from coming back.
    migrate.mended.clear()
    engine.run_job("migrate")
    wait_for(lambda: engine.workload("migrate").result is OutcomeKind.FAILED)
    api.crash.set()

    wait_for(lambda: engine.workload("api").attempts_started == 2)
    wait_for(lambda: engine.workload("api").ready)


def test_a_running_replica_stays_and_a_crashed_one_waits(engine):
    db, api = server(), server()
    engine.apply(DeploymentSpec("db", db, 1))
    engine.apply(DeploymentSpec("api", api, 1, depends_on=["db"]))
    wait_for(lambda: engine.workload("api").ready)

    engine.scale("db", 0)
    wait_for(lambda: not engine.workload("db").stopping)
    assert engine.workload("api").ready == 1
    assert engine.workload("api").waiting_for == ()

    api.crash.set()
    wait_for(lambda: engine.workload("api").waiting_for)
    wait_for(lambda: engine.workload("api").next_retry_delay is None)
    api_now = engine.workload("api")
    assert (api_now.queued, api_now.attempts_started) == (1, 1)

    engine.scale("db", 1)
    wait_for(lambda: engine.workload("api").ready)
    assert engine.workload("api").attempts_started == 2


def test_who_waits_leaves_the_slots_to_the_others(start):
    engine = start(max_workers=1)
    engine.apply(DeploymentSpec("api", server(), 1, depends_on=["migrate"]))
    engine.apply(JobSpec("other", Finite))
    wait_for(lambda: engine.workload("other").result is OutcomeKind.SUCCEEDED)

    engine.apply(JobSpec("migrate", Finite))

    wait_for(lambda: engine.workload("api").ready)


def test_who_is_in_line_for_a_slot_goes_back_to_waiting(start):
    engine = start(max_workers=2)
    engine.apply(DeploymentSpec("db", server(), 1))
    engine.apply(DeploymentSpec("busy", server(), 1))
    wait_for(lambda: engine.workload("db").ready and engine.workload("busy").ready)
    engine.apply(DeploymentSpec("api", server(), 1, depends_on=["db"]))
    assert waits(engine, "api") == {}

    # The slot of the dependency itself is the one that gets free.
    engine.scale("db", 0)
    wait_for(lambda: not engine.workload("db").stopping)

    assert waits(engine, "api") == {"db": "is not ready"}
    assert engine.workload("api").attempts_started == 0


def test_a_job_fails_with_the_one_it_waits_for(start):
    engine = start(run_mode=RunMode.STOP_ON_EMPTY)
    # The last one first: the failure goes down the chain in any order.
    engine.apply(JobSpec("send", Finite, depends_on=["report"]))
    engine.apply(JobSpec("report", Finite, max_attempts=3, depends_on=["migrate"]))
    engine.apply(JobSpec("migrate", Failing))

    engine.join()

    report, send = engine.workload("report"), engine.workload("send")
    assert (report.result, report.attempts_started) == (OutcomeKind.FAILED, 0)
    assert report.reason == "dependency 'migrate' failed"
    assert (send.result, send.attempts_started) == (OutcomeKind.FAILED, 0)
    assert send.reason == "dependency 'report' failed"
    assert report.waiting_for == ()


def test_a_job_fails_with_a_cancelled_one(engine):
    engine.apply(JobSpec("migrate", server()))
    engine.apply(JobSpec("report", Finite, depends_on=["migrate"]))
    assert waits(engine, "report") == {"migrate": "has not ended"}

    engine.cancel("migrate")

    wait_for(lambda: engine.workload("report").result is OutcomeKind.FAILED)
    assert engine.workload("report").reason == "dependency 'migrate' was cancelled"


def test_after_a_failure_the_job_is_run_again_and_a_deployment_starts(engine):
    migrate = flaky()
    engine.apply(JobSpec("migrate", migrate))
    engine.apply(DeploymentSpec("api", server(), 1, depends_on=["migrate"]))
    engine.apply(JobSpec("report", Finite, depends_on=["migrate"]))
    wait_for(lambda: engine.workload("report").result is OutcomeKind.FAILED)
    assert waits(engine, "api") == {"migrate": "failed"}
    # Too early: the Job it needs has not been mended yet.
    assert engine.run_job("report").result is OutcomeKind.FAILED

    migrate.mended.set()
    engine.run_job("migrate")

    wait_for(lambda: engine.workload("api").ready)
    engine.run_job("report")
    wait_for(lambda: engine.workload("report").result is OutcomeKind.SUCCEEDED)


def test_a_wrong_name_can_be_corrected_while_the_job_waits(engine):
    engine.apply(DeploymentSpec("db", server(), 1))
    first = engine.apply(JobSpec("report", Finite, depends_on=["bd"]))

    second = engine.apply(JobSpec("report", Finite, depends_on=["db"]))

    assert second.spec_version == first.spec_version + 1
    wait_for(lambda: engine.workload("report").result is OutcomeKind.SUCCEEDED)
    assert engine.workload("report").runs_started == 1


def test_another_dependency_makes_no_revision(engine):
    api = server()
    engine.apply(DeploymentSpec("api", api, 1))
    wait_for(lambda: engine.workload("api").ready)

    now = engine.apply(DeploymentSpec("api", api, 1, depends_on=["db"]))

    assert (now.spec_version, now.template_revision, now.ready) == (2, 1, 1)
    assert now.waiting_for == ()
    assert engine.scale("api", 2).depends_on == ("db",)
    assert waits(engine, "api") == {"db": "does not exist"}
    engine.apply(DeploymentSpec("api", api, 2))
    wait_for(lambda: engine.workload("api").ready == 2)


def test_a_removed_dependency_is_waited_for(engine):
    engine.apply(DeploymentSpec("db", server(), 1))
    wait_for(lambda: engine.workload("db").ready)
    engine.remove("db")
    engine.apply(DeploymentSpec("api", server(), 1, depends_on=["db"]))
    wait_for(lambda: waits(engine, "api") == {"db": "does not exist"})
    assert engine.workload("api").attempts_started == 0


def test_a_cycle_is_refused_and_changes_nothing(engine):
    engine.apply(DeploymentSpec("api", server(), 0, depends_on=["cache", "db"]))
    engine.apply(DeploymentSpec("db", server(), 0, depends_on=["disk"]))

    with pytest.raises(ValueError, match="cycle: disk -> api -> db -> disk"):
        engine.apply(DeploymentSpec("disk", server(), 0, depends_on=["api"]))
    with pytest.raises(ValueError, match="cycle: own -> own"):
        engine.apply(JobSpec("own", Finite, depends_on=["own"]))

    assert {item.name for item in engine.workloads()} == {"api", "db"}


@pytest.mark.parametrize(
    "graph, cycle",
    [
        ({"a": ["b"], "b": ["c"]}, None),
        ({"a": ["b", "c"], "b": ["d"], "c": ["d"]}, None),
        ({"a": ["a"]}, ("a", "a")),
        ({"a": ["b"], "b": ["a"]}, ("a", "b", "a")),
        # One that does not go through the start is not its own.
        ({"a": ["b"], "b": ["c"], "c": ["b"]}, None),
    ],
)
def test_find_cycle(graph, cycle):
    assert find_cycle("a", graph) == cycle


@pytest.mark.parametrize("names", [["db", "db"], ("db",)])
def test_names_are_kept_once(names):
    for spec in (
        DeploymentSpec("api", Finite, 1, depends_on=names),
        JobSpec("api", Finite, depends_on=names),
    ):
        assert prepare_spec(spec).spec.depends_on == ("db",)


@pytest.mark.parametrize(
    "names, message",
    [
        ("db", r"write \['db'\]"),
        ([""], "nonempty names"),
        ([" db"], "nonempty names"),
        ([1], "nonempty names"),
        ({"db": 1}, "must be a list of names"),
        (None, "must be a list of names"),
    ],
)
def test_wrong_names_are_refused(names, message):
    with pytest.raises(ValueError, match=message):
        prepare_spec(JobSpec("api", Finite, depends_on=names))


def test_a_name_that_does_not_exist_yet_is_told(engine):
    lines: list[str] = []
    sink = engine.logger.add(lambda line: lines.append(str(line)), level="WARNING")
    try:
        engine.apply(DeploymentSpec("api", server(), 1, depends_on=["bd"]))
        engine.apply(DeploymentSpec("web", server(), 1, depends_on=["api"]))
    finally:
        engine.logger.remove(sink)
    told = [line for line in lines if "does not exist yet" in line]
    assert len(told) == 1 and "'api' depends on 'bd'" in told[0]


def pool_of(*workloads) -> PoolThreadAgent.Config:
    return PoolThreadAgent.Config(workloads=list(workloads), execution_interval=0.05)


def test_the_children_of_a_pool_wait_for_each_other(engine):
    config = pool_of(
        JobSpec("report", Finite, depends_on=["migrate"]),
        JobSpec("migrate", Failing),
    )

    class Pool(PoolThreadAgent):
        ended: dict[str, str | None] = {}

        def on_close(self) -> None:
            for item in self.orchestrator.workloads():
                self.ended[item.name] = item.reason
            super().on_close()

    engine.apply(JobSpec("pool", AgentTemplate(Pool, config)))

    # Without the failure of `report` the pool would never end.
    wait_for(lambda: engine.workload("pool").result is not None)
    assert Pool.ended["report"] == "dependency 'migrate' failed"


@pytest.mark.parametrize(
    "names, message",
    [(["other"], "not in the pool"), (["child"], "form a cycle")],
)
def test_a_pool_refuses_dependencies_it_cannot_meet(engine, names, message):
    config = pool_of(JobSpec("child", Finite, depends_on=names))
    with pytest.raises(ValueError, match=message):
        engine.apply(JobSpec("pool", AgentTemplate(PoolThreadAgent, config)))
