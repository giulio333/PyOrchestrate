"""The paths users import from: every public name has one, and it does not go away.

`PUBLIC` is written by hand on purpose. Tutorials and videos show these imports, so a
name that disappears or moves must fail here, not in the project of a reader.
"""

import importlib
import pathlib
import re
import subprocess
import sys

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator, RunMode

_CONFIG_MAP = "PyOrchestrate.core.workloads.config_map"
_SPEC = "PyOrchestrate.core.workloads.spec"
_STATE = "PyOrchestrate.core.workloads.state"
_ORCHESTRATOR = "PyOrchestrate.core.orchestrator.orchestrator"
_GATEWAY = "PyOrchestrate.web_interface.gateway_routes"
_ASYNC = "PyOrchestrate.core.agent.async_agent"
_BASE = "PyOrchestrate.core.agent.base_agent"
_CONSUMER = "PyOrchestrate.core.agent.consumer_agent"
_LOOPING = "PyOrchestrate.core.agent.looping_agent"
_PERIODIC = "PyOrchestrate.core.agent.periodic_agent"
_POOL = "PyOrchestrate.core.agent.pool_agent"
_PROGRAM = "PyOrchestrate.core.agent.program_agent"
_ERRORS = "PyOrchestrate.core.capabilities.errors"
_COM = "PyOrchestrate.core.plugins.com"
_HEARTBEAT = "PyOrchestrate.core.plugins.heartbeat"
_VALIDATION = "PyOrchestrate.core.utilities.validation"

# Public module -> name -> the module of `core` that defines it.
PUBLIC: dict[str, dict[str, str]] = {
    "PyOrchestrate": {
        "AgentTemplate": _SPEC,
        "ConfigMapRef": _CONFIG_MAP,
        "ConfigMapSnapshot": _CONFIG_MAP,
        "ConfigMapSpec": _CONFIG_MAP,
        "ConfigValue": _CONFIG_MAP,
        "DeploymentSpec": _SPEC,
        "GatewayConfig": _GATEWAY,
        "JobSpec": _SPEC,
        "Orchestrator": _ORCHESTRATOR,
        "OrchestratorEvent": "PyOrchestrate.core.utilities.event",
        "OutcomeKind": "PyOrchestrate.core.attempt",
        "ReportedState": "PyOrchestrate.core.orchestrator.reported_states",
        "RevisionCount": _STATE,
        "UnmetDependency": _STATE,
        "RouteSpec": _GATEWAY,
        "RunMode": _ORCHESTRATOR,
        "ServiceSpec": "PyOrchestrate.core.capabilities.service",
        "StateField": "PyOrchestrate.core.messages",
        "WorkloadSnapshot": _STATE,
        "WorkloadSpec": _SPEC,
    },
    "PyOrchestrate.agent": {
        "AsyncAgent": _ASYNC,
        "AsyncProcessAgent": _ASYNC,
        "AsyncThreadAgent": _ASYNC,
        "BaseAgent": _BASE,
        "BaseProcessAgent": _BASE,
        "BaseThreadAgent": _BASE,
        "CapabilityError": _ERRORS,
        "ConsumerAgent": _CONSUMER,
        "ConsumerProcessAgent": _CONSUMER,
        "ConsumerThreadAgent": _CONSUMER,
        "LoopingAgent": _LOOPING,
        "LoopingProcessAgent": _LOOPING,
        "LoopingThreadAgent": _LOOPING,
        "NonRecoverableException": "PyOrchestrate.core.base.exceptions",
        "PeriodicAgent": _PERIODIC,
        "PeriodicProcessAgent": _PERIODIC,
        "PeriodicThreadAgent": _PERIODIC,
        "PoolProcessAgent": _POOL,
        "PoolThreadAgent": _POOL,
        "ProgramAgent": _PROGRAM,
        "ProgramProcessAgent": _PROGRAM,
        "ProgramThreadAgent": _PROGRAM,
        "ServiceError": _ERRORS,
        "capability": "PyOrchestrate.core.capabilities.declaration",
    },
    "PyOrchestrate.config": {
        "ConfigValidationError": _VALIDATION,
        "ConfigValidationWarning": _VALIDATION,
        "LoggerConfig": "PyOrchestrate.core.base.utilities",
        "LoggerFactory": "PyOrchestrate.utilities.logguru",
        "ValidationPolicy": _VALIDATION,
        "check": _VALIDATION,
    },
    "PyOrchestrate.plugins": {
        "AgentHeartbeatTimerPlugin": _HEARTBEAT,
        "OrchestratorHeartbeatPlugin": _HEARTBEAT,
        "PluginProtocol": "PyOrchestrate.core.plugins.plugin_protocols",
        "PostgreSQLPlugin": "PyOrchestrate.core.plugins.postgresql",
        "SocketType": _COM,
        "ZeroMQPair": _COM,
        "ZeroMQPoller": _COM,
        "ZeroMQPubSub": _COM,
        "ZeroMQPushPull": _COM,
        "ZeroMQReqRep": _COM,
        "ZeroMQRouterDealer": _COM,
        "ZeroMQSocketPlugin": _COM,
        "check_plugin": "PyOrchestrate.core.plugins.testing",
    },
}

every_module = pytest.mark.parametrize("module", PUBLIC)


def _run(code: str) -> subprocess.CompletedProcess[str]:
    """Run some code in a new interpreter, where nothing is imported yet."""
    return subprocess.run(
        [sys.executable, "-W", "error", "-c", code], capture_output=True, text=True
    )


@every_module
def test_the_public_names_are_these(module):
    names = set(importlib.import_module(module).__all__) - {"__version__"}

    assert names == set(PUBLIC[module])


@pytest.mark.parametrize(
    "module, name", [(module, name) for module in PUBLIC for name in PUBLIC[module]]
)
def test_a_public_name_is_the_one_in_core(module, name):
    source = importlib.import_module(PUBLIC[module][name])

    assert getattr(importlib.import_module(module), name) is getattr(source, name)


def test_the_client_module_does_not_offer_what_it_takes_from_core():
    client = importlib.import_module("PyOrchestrate.client")

    assert set(client.__all__) == {"OrchestratorUnavailable", "request"}


@every_module
def test_dir_lists_the_public_names(module):
    loaded = importlib.import_module(module)

    assert set(loaded.__all__) <= set(dir(loaded))


def test_no_name_has_two_public_paths():
    names = [name for module in PUBLIC.values() for name in module]

    assert len(names) == len(set(names))


@every_module
def test_unknown_name_raises(module):
    loaded = importlib.import_module(module)

    with pytest.raises(AttributeError, match="NoSuchName"):
        loaded.NoSuchName


@every_module
def test_module_can_be_imported_first(module):
    result = _run(f"from {module} import *")

    assert result.returncode == 0, result.stderr


@every_module
def test_module_can_follow_the_orchestrator(module):
    result = _run(f"import PyOrchestrate.core.orchestrator\nfrom {module} import *")

    assert result.returncode == 0, result.stderr


def test_the_package_stays_light():
    result = _run(
        "import sys, PyOrchestrate\n"
        "heavy = {'zmq', 'PyOrchestrate.core.orchestrator.orchestrator'}\n"
        "print(sorted(heavy & set(sys.modules)))"
    )

    assert result.stdout.strip() == "[]", result.stderr


def test_an_agent_from_the_public_path_runs_in_a_process(tmp_path):
    from test.public_imports_agent import Once

    written = tmp_path / "written"
    engine = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.STOP_ON_EMPTY, enable_command_interface=False
        )
    )
    engine.start()
    config = Once.Config(path=str(written))
    engine.apply(JobSpec("once", AgentTemplate(Once, config=config)))
    engine.join()

    assert pathlib.Path(written).read_text() == "done"


@pytest.mark.parametrize("language", ["", "it/"])
def test_the_imports_page_lists_every_public_name(language):
    page = (
        pathlib.Path(__file__)
        .parents[1]
        .joinpath(f"docs/{language}learn/introduction/imports.mdx")
    )
    text = page.read_text()

    missing = [n for names in PUBLIC.values() for n in names if f"`{n}`" not in text]
    assert missing == []


@pytest.mark.slow
def test_a_type_checker_reports_a_wrong_name(tmp_path):
    pytest.importorskip("mypy")
    files = []
    for number, module in enumerate(PUBLIC):
        files.append(tmp_path / f"wrong_{number}.py")
        files[-1].write_text(f"from {module} import NoSuchName\n")

    # One run for all of them: each one reads the whole package again.
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--no-incremental", *map(str, files)],
        capture_output=True,
        text=True,
        cwd=pathlib.Path(__file__).parents[1],
    )

    reported = set(
        re.findall(r'"([\w.]+)" has no attribute "NoSuchName"', result.stdout)
    )
    assert reported == set(PUBLIC), result.stdout + result.stderr
