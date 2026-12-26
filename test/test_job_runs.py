"""A Job is defined, edited and run, over real orchestrators."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Thread

import pytest

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
)
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.utilities.validation import check
from PyOrchestrate.core.workloads.controller import WorkloadTypeError
from PyOrchestrate.core.workloads.spec import prepare_spec
from test.test_workload_lifecycle import Failing, Finite, wait_for


@pytest.fixture
def engine():
    orchestrator = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=1)
    )
    orchestrator.start()
    try:
        yield orchestrator
    finally:
        orchestrator.shutdown()


def ended(engine: Orchestrator, name: str = "job"):
    """The snapshot of the Job, once its latest run has a result."""
    wait_for(lambda: engine.workload(name).result is not None)
    return engine.workload(name)


def until_stopped() -> type[BaseThreadAgent]:
    """An agent of its own for each test, that runs until it is asked to stop."""

    class Waiting(BaseThreadAgent):
        def execute(self):
            super().execute()
            self.control_events.stop_event.wait(8)

    return Waiting


def gated() -> type:
    """An agent that says when it runs, and ends only when it is let."""

    class Gated(BaseThreadAgent):
        entered = Event()
        release = Event()

        def execute(self):
            super().execute()
            self.entered.set()
            assert self.release.wait(8)

    return Gated


@pytest.mark.parametrize(
    "agent, result",
    [(Finite, OutcomeKind.SUCCEEDED), (Failing, OutcomeKind.FAILED)],
)
def test_a_job_with_a_result_runs_again_as_another_run(engine, agent, result):
    engine.apply(JobSpec("job", AgentTemplate(agent)))
    first = ended(engine)
    assert first.result is result

    accepted = engine.run_job("job")
    second = ended(engine)

    assert accepted.workload_id == second.workload_id != first.workload_id
    assert (second.result, second.attempts_started) == (result, 1)
    assert [item.name for item in engine.workloads()] == ["job"]


def test_a_cancelled_job_runs_again_and_can_be_cancelled_again(engine):
    engine.apply(JobSpec("job", AgentTemplate(until_stopped())))
    for _ in range(2):
        wait_for(lambda: engine.workload("job").active == 1)
        assert engine.workload("job").result is None
        engine.cancel("job")
        assert ended(engine).result is OutcomeKind.CANCELLED
        engine.run_job("job")


def test_every_attempt_of_the_limit_is_there_again(engine):
    now = [100.0]
    engine._controller._clock = lambda: now[0]

    def fail_twice():
        wait_for(lambda: engine.workload("job").next_retry_delay is not None)
        assert engine.workload("job").attempts_started == 1
        now[0] += 60
        engine._controller.wake()
        return ended(engine)

    engine.apply(JobSpec("job", AgentTemplate(Failing), max_attempts=2))
    assert fail_twice().attempts_started == 2
    engine.run_job("job")
    second = fail_twice()
    assert (second.result, second.attempts_started) == (OutcomeKind.FAILED, 2)


def test_the_history_tells_the_runs_apart(engine):
    engine.apply(JobSpec("job", AgentTemplate(Finite)))
    first = ended(engine)
    engine.run_job("job")
    second = ended(engine)

    for name in ("agent_registered", "agent_terminated"):
        wait_for(lambda: len(engine.event_bus.get_history(event_type=name)) == 2)
        events = engine.event_bus.get_history(event_type=name)
        assert [event.agent for event in events] == ["job", "job"]
        assert {event.data["workload_id"] for event in events} == {
            str(first.workload_id),
            str(second.workload_id),
        }


def test_a_job_that_still_runs_is_refused(engine):
    agent = gated()
    try:
        engine.apply(JobSpec("job", AgentTemplate(agent)))
        assert agent.entered.wait(5)
        before = engine.workload("job")
        with pytest.raises(ValueError, match="'job' has not ended"):
            engine.run_job("job")
        assert engine.workload("job").workload_id == before.workload_id

        # Cancelled, it is still the last attempt until that has stopped.
        assert engine.cancel("job").stopping == 1
        with pytest.raises(ValueError, match="'job' has not ended"):
            engine.run_job("job")
    finally:
        agent.release.set()
    assert ended(engine).result is OutcomeKind.CANCELLED
    engine.run_job("job")
    assert ended(engine).result is OutcomeKind.SUCCEEDED


def test_a_job_that_waits_is_refused(engine):
    engine.apply(JobSpec("retry", AgentTemplate(Failing), max_attempts=9))
    wait_for(lambda: engine.workload("retry").next_retry_delay is not None)
    with pytest.raises(ValueError, match="'retry' has not ended"):
        engine.run_job("retry")
    engine.cancel("retry")

    agent = gated()
    try:
        engine.apply(JobSpec("job", AgentTemplate(agent)))
        assert agent.entered.wait(5)
        assert engine.apply(JobSpec("queued", AgentTemplate(Finite))).queued == 1
        with pytest.raises(ValueError, match="'queued' has not ended"):
            engine.run_job("queued")
    finally:
        agent.release.set()


def test_only_a_known_job_is_run_again(engine):
    engine.apply(DeploymentSpec("app", AgentTemplate(Finite), 0))
    with pytest.raises(WorkloadTypeError, match="'app' is not a Job"):
        engine.run_job("app")
    with pytest.raises(KeyError):
        engine.run_job("missing")
    engine.apply(JobSpec("job", AgentTemplate(Finite)))
    ended(engine)
    engine.stop()
    with pytest.raises(RuntimeError):
        engine.run_job("job")


def test_without_a_free_slot_the_new_run_waits_for_one(engine):
    engine.apply(JobSpec("job", AgentTemplate(Finite)))
    first = ended(engine)
    agent = gated()
    try:
        engine.apply(JobSpec("held", AgentTemplate(agent)))
        assert agent.entered.wait(5)
        accepted = engine.run_job("job")
        assert (accepted.queued, accepted.attempts_started) == (1, 0)
        assert accepted.result is None
        with pytest.raises(ValueError, match="'job' has not ended"):
            engine.run_job("job")
    finally:
        agent.release.set()
    second = ended(engine)
    assert second.workload_id == accepted.workload_id != first.workload_id


def recorder() -> tuple[type, list]:
    """An agent that writes down the settings each run had."""
    seen: list = []

    class Recorder(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            label: str = "default"
            title: str = ""
            other: list = []

            @check("title", "could not derive title")
            def derive_title(self) -> bool:
                # Derived, as a Config of a user may do.
                self.title = f"<{self.label}>"
                return True

        config: Config

        def execute(self):
            super().execute()
            seen.append((self.config.label, self.config.title, self.config.other))

    return Recorder, seen


def test_values_of_a_config_map_are_those_of_now(engine):
    agent, seen = recorder()
    engine.apply_config_map(ConfigMapSpec("site", {"label": "wrong"}))
    refs = {"label": ConfigMapRef("site", "label")}
    spec = JobSpec("job", AgentTemplate(agent, config_refs=refs))
    engine.apply(spec)
    ended(engine)

    engine.apply_config_map(ConfigMapSpec("site", {"label": "right"}))
    engine.run_job("job")
    second = ended(engine)

    # Also in the fields the Config derives from them.
    assert [run[:2] for run in seen] == [("wrong", "<wrong>"), ("right", "<right>")]
    # And the Job is the one of the same spec, as it was before.
    assert engine.apply(spec).workload_id == second.workload_id


def test_the_spec_applied_last_is_the_one_that_runs_again(engine):
    """Equal settings, so the same Job, but now taken from a ConfigMap."""
    agent, seen = recorder()
    first = engine.apply(JobSpec("job", AgentTemplate(agent, agent.Config(label="a"))))
    ended(engine)
    engine.apply_config_map(ConfigMapSpec("site", {"label": "a"}))
    refs = {"label": ConfigMapRef("site", "label")}
    same = engine.apply(JobSpec("job", AgentTemplate(agent, config_refs=refs)))
    assert same.workload_id == first.workload_id

    engine.apply_config_map(ConfigMapSpec("site", {"label": "b"}))
    engine.run_job("job")
    ended(engine)
    assert [run[0] for run in seen] == ["a", "b"]


def test_a_config_map_that_is_gone_refuses_the_run(engine):
    agent, seen = recorder()
    engine.apply_config_map(ConfigMapSpec("site", {"label": "first"}))
    refs = {"label": ConfigMapRef("site", "label")}
    engine.apply(JobSpec("job", AgentTemplate(agent, config_refs=refs)))
    first = ended(engine)

    engine.apply_config_map(ConfigMapSpec("site", {"renamed": "first"}))
    with pytest.raises(ValueError, match="'site' key 'label': key does not exist"):
        engine.run_job("job")
    engine.remove_config_map("site")
    with pytest.raises(ValueError, match="'site' .*ConfigMap does not exist"):
        engine.run_job("job")
    # The result of the last run is still there to read.
    assert engine.workload("job") == first
    assert len(seen) == 1


def test_the_settings_are_those_applied_whatever_happens_to_them_later(engine):
    agent, seen = recorder()
    config = agent.Config(label="mine", other=["a"])
    engine.apply(JobSpec("job", AgentTemplate(agent, config)))
    ended(engine)
    config.label = "changed"
    config.other.append("b")

    for _ in range(2):
        engine.run_job("job")
        ended(engine)
    assert seen == [("mine", "<mine>", ["a"])] * 3


def test_a_validator_that_breaks_refuses_the_run_as_any_other_reason(engine):
    class Fragile(BaseThreadAgent):
        broken = False

        class Config(BaseThreadAgent.Config):
            @check("region", "could not check region")
            def check_region(self) -> bool:
                if Fragile.broken:
                    raise KeyError("region")
                return True

        def execute(self):
            super().execute()

    engine.apply(JobSpec("job", AgentTemplate(Fragile)))
    first = ended(engine)
    Fragile.broken = True
    # Not a KeyError, which says that there is no such workload.
    with pytest.raises(ValueError, match="'job' cannot run.*region"):
        engine.run_job("job")
    assert engine.workload("job") == first


def test_of_two_later_runs_at_once_one_is_refused(engine):
    """Both have seen the same result, and the first may be over before the other."""
    # The agent of the new run validates its Config too, and must not wait.
    together = Barrier(2, action=lambda: setattr(Slow, "meet", False))

    class Slow(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            @check("label", "could not check concurrent run")
            def check_concurrent_run(self) -> bool:
                if Slow.meet:
                    together.wait(5)
                return True

        meet = False
        runs: list = []

        def execute(self):
            super().execute()
            self.runs.append(1)

    engine.apply(JobSpec("job", AgentTemplate(Slow)))
    ended(engine)
    Slow.meet = True
    with ThreadPoolExecutor(2) as pool:
        asked = [pool.submit(engine.run_job, "job") for _ in range(2)]
        errors = [future.exception() for future in asked]

    assert sorted(type(error) for error in errors if error) == [ValueError]
    ended(engine)
    assert len(Slow.runs) == 2


def test_a_run_decided_on_an_older_one_is_refused(engine):
    """The one of two at once that comes when the other has already ended."""

    class Late(BaseThreadAgent):
        """Its Config lets the other run go first, and waits for its result."""

        class Config(BaseThreadAgent.Config):
            @check("label", "could not check current run")
            def check_current_run(self) -> bool:
                if Late.armed:
                    Late.armed = False
                    engine.run_job("late")
                    ended(engine, "late")
                return True

        armed = False

        def execute(self):
            super().execute()

    engine.apply(JobSpec("late", AgentTemplate(Late)))
    first = ended(engine, "late")
    Late.armed = True
    with pytest.raises(ValueError, match="'late' was run or defined again meanwhile"):
        engine.run_job("late")
    # The other one did run, and its result is not lost.
    assert not Late.armed
    assert engine.workload("late").result is OutcomeKind.SUCCEEDED
    assert engine.workload("late").workload_id != first.workload_id


def test_a_config_map_that_changes_meanwhile_refuses_the_run(engine):
    class Moving(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            label: str = ""

            @check("label", "could not check ConfigMap")
            def check_config_map(self) -> bool:
                if Moving.armed:
                    Moving.armed = False
                    engine.apply_config_map(ConfigMapSpec("site", {"label": "b"}))
                return True

        armed = False

        def execute(self):
            super().execute()

    engine.apply_config_map(ConfigMapSpec("site", {"label": "a"}))
    refs = {"label": ConfigMapRef("site", "label")}
    engine.apply(JobSpec("job", AgentTemplate(Moving, config_refs=refs)))
    first = ended(engine)
    Moving.armed = True
    with pytest.raises(ValueError, match="ConfigMap 'site' changed"):
        engine.run_job("job")
    assert engine.workload("job") == first
    engine.run_job("job")
    ended(engine)


def test_a_run_is_no_change_of_the_resources(engine):
    engine.apply(JobSpec("job", AgentTemplate(Finite)))
    ended(engine)
    before = engine.generation
    engine.run_job("job")
    ended(engine)
    assert engine.generation == before


def test_a_manual_job_waits_to_be_run(engine):
    job = engine.apply(JobSpec("job", Finite, start="manual"))
    assert (job.start, job.runs_started, job.result) == ("manual", 0, None)
    assert (job.queued, job.active, job.attempts_started) == (0, 0, 0)
    assert job.edited_since_run is False
    # Cancelling what never ran does nothing, and shutting down neither.
    assert engine.cancel("job") == job
    engine.shutdown()
    assert engine.workload("job").result is None


def test_an_automatic_job_says_so(engine):
    job = engine.apply(JobSpec("job", Finite))
    assert (job.start, job.runs_started) == ("auto", 1)
    app = engine.apply(DeploymentSpec("app", Finite, 0))
    assert (app.start, app.runs_started, app.edited_since_run) == (None, None, None)


def test_a_manual_job_does_not_keep_the_orchestrator_open():
    """In STOP_ON_EMPTY, the default."""
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    try:
        engine.apply(JobSpec("idle", Finite, start="manual"))
        engine.apply(JobSpec("job", Finite))
        joined = Thread(target=engine.join)
        joined.start()
        joined.join(8)
        assert not joined.is_alive()
        assert engine.workload("job").result is OutcomeKind.SUCCEEDED
        idle = engine.workload("idle")
        assert (idle.runs_started, idle.result) == (0, None)
    finally:
        engine.shutdown()


def test_an_edit_starts_nothing(engine):
    agent, seen = recorder()

    def apply(label):
        spec = JobSpec("job", AgentTemplate(agent, agent.Config(label=label)))
        return engine.apply(spec)

    first = apply("a")
    ended(engine)
    edited = apply("b")
    assert (edited.workload_id, edited.runs_started) == (first.workload_id, 1)
    assert edited.result is OutcomeKind.SUCCEEDED
    assert (edited.spec_version, edited.template_revision) == (2, 2)
    assert (edited.edited_since_run, edited.queued, edited.active) == (True, 0, 0)
    # Back to what ran.
    assert apply("a").edited_since_run is False
    assert len(seen) == 1


@pytest.mark.parametrize(
    "changes, edited", [({"max_attempts": 2}, True), ({"start": "manual"}, False)]
)
def test_what_the_next_run_does_not_use_is_no_edit_of_it(engine, changes, edited):
    engine.apply(JobSpec("job", Finite))
    ended(engine)
    job = engine.apply(JobSpec("job", Finite, **changes))
    assert job.edited_since_run is edited
    assert (job.spec_version, job.template_revision, job.runs_started) == (2, 1, 1)


def test_a_setting_that_the_constructor_draws_from_the_day_is_an_edit(engine):
    today = ["26"]
    seen = []

    class Daily(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            def __init__(self, day=None, **kwargs):
                super().__init__(**kwargs)
                self.day = day or today[0]

        config: Config

        def execute(self):
            super().execute()
            seen.append(self.config.day)

    spec = JobSpec("job", AgentTemplate(Daily, Daily.Config()))
    engine.apply(spec)
    ended(engine)
    today[0] = "27"
    # The same object is the same choice, whatever the default is by now.
    same = engine.apply(spec)
    assert (same.spec_version, same.edited_since_run) == (1, False)
    edited = engine.apply(JobSpec("job", AgentTemplate(Daily, Daily.Config())))
    assert (edited.spec_version, edited.edited_since_run) == (2, True)
    engine.run_job("job")
    ended(engine)
    assert seen == ["26", "27"]


def test_from_manual_to_automatic_starts_nothing(engine):
    engine.apply(JobSpec("job", Finite, start="manual"))
    job = engine.apply(JobSpec("job", Finite))
    assert (job.start, job.runs_started, job.queued) == ("auto", 0, 0)


class FiniteProcess(BaseProcessAgent):
    def execute(self):
        super().execute()


def test_an_open_run_ends_as_it_started(engine):
    now = [100.0]
    engine._controller._clock = lambda: now[0]
    engine.apply(JobSpec("job", Failing, max_attempts=2))
    wait_for(lambda: engine.workload("job").next_retry_delay is not None)
    # Another agent, which would succeed, and more attempts.
    edited = engine.apply(JobSpec("job", FiniteProcess, max_attempts=5))
    assert (edited.edited_since_run, edited.runs_started) == (True, 1)
    now[0] += 60
    engine._controller.wake()
    job = ended(engine)
    assert (job.result, job.attempts_started) == (OutcomeKind.FAILED, 2)
    assert (job.edited_since_run, job.queued) == (True, 0)


def test_the_same_spec_is_no_edit_after_its_config_map_changed(engine):
    agent, seen = recorder()
    engine.apply_config_map(ConfigMapSpec("site", {"label": "a"}))
    refs = {"label": ConfigMapRef("site", "label")}
    spec = JobSpec("job", AgentTemplate(agent, config_refs=refs))
    engine.apply(spec)
    before = ended(engine)
    engine.apply_config_map(ConfigMapSpec("site", {"label": "b"}))
    assert engine.apply(spec) == before
    assert len(seen) == 1


def test_a_job_and_a_deployment_cannot_share_a_name(engine):
    engine.apply(JobSpec("job", Finite, start="manual"))
    with pytest.raises(ValueError, match="Conflicting workload spec for 'job'"):
        engine.apply(DeploymentSpec("job", Finite, 1))
    engine.apply(DeploymentSpec("app", Finite, 0))
    with pytest.raises(ValueError, match="Conflicting workload spec for 'app'"):
        engine.apply(JobSpec("app", Finite))


def test_a_wrong_setting_is_corrected_and_the_job_run_again(engine):
    class Download(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            url: str = ""

        config: Config

        def execute(self):
            super().execute()
            if self.config.url != "right":
                raise RuntimeError(f"404 {self.config.url}")

    def download(url):
        return JobSpec("job", AgentTemplate(Download, Download.Config(url=url)))

    engine.apply(download("wrong"))
    first = ended(engine)
    assert (first.result, first.reason) == (
        OutcomeKind.FAILED,
        "RuntimeError: 404 wrong",
    )
    engine.apply(download("right"))
    accepted = engine.run_job("job")
    assert (accepted.edited_since_run, accepted.reason) == (False, None)
    last = ended(engine)
    assert (last.result, last.runs_started) == (OutcomeKind.SUCCEEDED, 2)


def test_the_first_run_of_a_manual_job(engine):
    waiting = engine.apply(JobSpec("job", Finite, start="manual"))
    accepted = engine.run_job("job")
    assert accepted.workload_id != waiting.workload_id
    last = ended(engine)
    assert (last.workload_id, last.runs_started) == (accepted.workload_id, 1)
    assert last.result is OutcomeKind.SUCCEEDED


def interrupted(meanwhile) -> type:
    """An agent whose Config, once armed, does something while a run is prepared."""

    class Interrupted(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            @check("label", "could not check")
            def check_meanwhile(self) -> bool:
                if Interrupted.armed:
                    Interrupted.armed = False
                    meanwhile(Interrupted)
                return True

        armed = False

        def execute(self):
            super().execute()

    return Interrupted


def test_of_two_first_runs_at_once_one_is_refused(engine):
    """Also when the other has already ended."""

    def run_first(_):
        engine.run_job("job")
        ended(engine)

    agent = interrupted(run_first)
    engine.apply(JobSpec("job", agent, start="manual"))
    agent.armed = True
    with pytest.raises(ValueError, match="'job' was run or defined again meanwhile"):
        engine.run_job("job")
    job = engine.workload("job")
    assert (job.runs_started, job.result) == (1, OutcomeKind.SUCCEEDED)


def test_an_edit_while_a_run_is_prepared_refuses_the_run(engine):
    agent = interrupted(
        lambda cls: engine.apply(JobSpec("job", cls, max_attempts=3, start="manual"))
    )
    engine.apply(JobSpec("job", agent, start="manual"))
    agent.armed = True
    with pytest.raises(ValueError, match="'job' was changed meanwhile"):
        engine.run_job("job")
    # The edit is not lost, and the Job runs when it is asked again.
    assert engine.workload("job").spec_version == 2
    assert engine.run_job("job").runs_started == 1
    assert ended(engine).edited_since_run is False


def test_a_job_defined_again_while_a_run_is_prepared_refuses_the_run(engine):
    def define_again(cls):
        engine.remove("job")
        wait_for(lambda: not engine.workloads())
        engine.apply(JobSpec("job", cls, start="manual"))

    agent = interrupted(define_again)
    engine.apply(JobSpec("job", agent, start="manual"))
    agent.armed = True
    with pytest.raises(ValueError, match="'job' was run or defined again meanwhile"):
        engine.run_job("job")
    assert engine.workload("job").runs_started == 0


def test_a_first_run_without_its_config_map_is_refused(engine):
    agent, seen = recorder()
    engine.apply_config_map(ConfigMapSpec("site", {"label": "a"}))
    refs = {"label": ConfigMapRef("site", "label")}
    template = AgentTemplate(agent, config_refs=refs)
    waiting = engine.apply(JobSpec("job", template, start="manual"))
    engine.remove_config_map("site")
    with pytest.raises(ValueError, match="'job' cannot run: .*does not exist"):
        engine.run_job("job")
    assert engine.workload("job") == waiting
    assert not seen


def test_new_values_of_a_config_map_are_a_new_revision(engine):
    agent, seen = recorder()
    engine.apply_config_map(ConfigMapSpec("site", {"label": "a"}))
    refs = {"label": ConfigMapRef("site", "label")}
    engine.apply(JobSpec("job", AgentTemplate(agent, config_refs=refs)))
    ended(engine)
    engine.apply_config_map(ConfigMapSpec("site", {"label": "b"}))
    engine.run_job("job")
    job = ended(engine)
    assert (job.template_revision, job.spec_version) == (2, 1)
    assert job.edited_since_run is False
    assert [run[0] for run in seen] == ["a", "b"]


def test_join_waits_for_a_job_run_again():
    """In STOP_ON_EMPTY, the default, while something else keeps it open."""
    agent = gated()
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=2)
    )
    engine.start()
    try:
        engine.apply(DeploymentSpec("app", AgentTemplate(until_stopped()), 1))
        agent.release.set()
        engine.apply(JobSpec("job", AgentTemplate(agent)))
        first = ended(engine)
        joined = Thread(target=engine.join)
        joined.start()
        wait_for(lambda: engine._controller._armed)

        agent.entered.clear()
        agent.release.clear()
        second = engine.run_job("job")
        assert agent.entered.wait(5)
        engine.scale("app", 0)
        wait_for(lambda: engine.worker_pool.occupied_count == 1)
        # Only the new run is left, and it is something left to run.
        joined.join(0.3)
        assert joined.is_alive()

        agent.release.set()
        joined.join(8)
        assert not joined.is_alive()
        last = engine.workload("job")
        assert last.workload_id == second.workload_id != first.workload_id
        assert last.result is OutcomeKind.SUCCEEDED
        with pytest.raises(RuntimeError):
            engine.run_job("job")
    finally:
        agent.release.set()
        engine.shutdown()


class Settable(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        url: str = ""

    config: Config

    def execute(self):
        super().execute()


def manual(name: str = "job", **options) -> JobSpec:
    return JobSpec(name, Settable, start="manual", **options)


def accept_managed(engine: Orchestrator, spec: JobSpec) -> None:
    """What a manifest does with a Job it declares."""
    engine._accept(prepare_spec(spec), managed=True)


def test_the_resources_hold_what_the_author_of_a_job_declared(engine):
    template = AgentTemplate(Settable, Settable.Config(url="a"))
    engine.apply(JobSpec("job", template, max_attempts=2, start="manual"))
    resources = engine.resources()
    assert dict(resources.jobs) == {}
    job = resources.jobs_in_code["job"]
    assert (job.agent_class, job.max_attempts, job.start) == (Settable, 2, "manual")
    assert job.declaration.values == {"url": "a"}
    assert resources.classes_in_code == (Settable,)
    assert resources.agent_classes == ()


def test_the_generation_ignores_the_jobs_of_a_program(engine):
    before = engine.generation
    engine.apply(manual())
    engine.apply(manual(max_attempts=2))
    engine.run_job("job")
    ended(engine)
    engine.remove("job")
    assert engine.generation == before


def test_the_generation_counts_the_definitions_of_a_manifest(engine):
    before = engine.generation
    accept_managed(engine, manual())
    assert engine.generation == before + 1
    assert engine.resources().agent_classes == (Settable,)
    engine.run_job("job")
    ended(engine)
    assert engine.generation == before + 1
    # From code: it stays with the manifest.
    engine.apply(manual(max_attempts=2))
    assert engine.generation == before + 2
    assert list(engine.resources().jobs) == ["job"]
    assert dict(engine.resources().jobs_in_code) == {}
    engine.remove("job")
    assert engine.generation == before + 3
    assert dict(engine.resources().jobs) == {}


def test_a_run_with_new_values_is_no_change_of_a_managed_job(engine):
    engine.apply_config_map(ConfigMapSpec("site", {"url": "a"}))
    refs = {"url": ConfigMapRef("site", "url")}
    spec = JobSpec("job", AgentTemplate(Settable, config_refs=refs))
    maps = {
        name: item.prepared for name, item in engine.resources().config_maps.items()
    }
    engine._accept(prepare_spec(spec, config_maps=maps), managed=True)
    ended(engine)
    engine.apply_config_map(ConfigMapSpec("site", {"url": "b"}))
    before = engine.resources()
    assert engine.run_job("job").template_revision == 2
    ended(engine)
    assert engine.resources() == before


def test_a_run_does_not_declare_what_the_constructor_drew_that_day(engine):
    today = ["26"]

    class Daily(BaseThreadAgent):
        class Config(BaseThreadAgent.Config):
            day: str = ""

            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.day = kwargs.get("day", today[0])

        config: Config

        def execute(self):
            super().execute()

    accept_managed(engine, JobSpec("job", AgentTemplate(Daily, Daily.Config())))
    ended(engine)
    before = engine.resources()
    declared = before.jobs["job"].declaration
    assert dict(declared.values) == {}
    today[0] = "27"
    engine.run_job("job")
    ended(engine)
    assert engine.resources() == before
    assert engine.resources().jobs["job"].declaration == declared


def test_managing_a_job_only_marks_it(engine):
    engine.apply(JobSpec("job", Settable))
    before = ended(engine)
    generation = engine.generation
    assert engine._manage_job("job") == before
    assert engine.workload("job") == before
    assert engine.generation == generation + 1
    assert engine.resources().agent_classes == (Settable,)
    engine._manage_job("job")
    assert engine.generation == generation + 1


def test_only_a_job_that_is_there_can_be_managed(engine):
    engine.apply(DeploymentSpec("app", Settable, 0))
    with pytest.raises(WorkloadTypeError):
        engine._manage_job("app")
    with pytest.raises(KeyError):
        engine._manage_job("none")


def test_the_version_of_a_job_is_the_one_of_its_definition(engine):
    def version():
        return engine.resources().jobs_in_code["job"].version

    engine.apply(manual())
    first = version()
    engine.run_job("job")
    ended(engine)
    assert version() == first
    engine.apply(manual(max_attempts=2))
    edited = version()
    engine.remove("job")
    engine.apply(manual())
    assert len({first, edited, version()}) == 3
