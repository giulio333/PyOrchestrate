"""Connection ownership and error reporting without a PostgreSQL server."""

import sys
import traceback
from types import SimpleNamespace

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.plugins.postgresql import PostgreSQLPlugin


class Connection:
    def __init__(self):
        self.close_calls = 0
        self.closed = False

    def close(self):
        self.close_calls += 1
        self.closed = True


@pytest.fixture
def driver(monkeypatch):
    calls = []

    def connect(dsn, *, connect_timeout, autocommit, **parameters):
        connection = Connection()
        calls.append((dsn, connect_timeout, autocommit, connection))
        connection.parameters = parameters
        return connection

    stub = SimpleNamespace(connect=connect, Error=RuntimeError)
    monkeypatch.setitem(sys.modules, "psycopg", stub)
    monkeypatch.setenv("TEST_DATABASE_DSN", "dbname=example")
    return stub, calls


def test_connection_opens_during_initialize_and_closes_once(driver, monkeypatch):
    _, calls = driver
    plugin = PostgreSQLPlugin(dsn_env="TEST_DATABASE_DSN", connect_timeout=7)
    assert not plugin.required
    assert not plugin.available
    assert not calls
    with pytest.raises(RuntimeError, match="unavailable"):
        _ = plugin.connection

    monkeypatch.setenv("TEST_DATABASE_DSN", "dbname=updated")
    plugin.initialize()
    connection = plugin.connection
    assert plugin.available
    assert calls == [("dbname=updated", 7, True, connection)]

    plugin.finalize()
    plugin.finalize()
    assert connection.close_calls == 1
    assert not plugin.available
    with pytest.raises(RuntimeError, match="unavailable"):
        _ = plugin.connection


def test_missing_dsn_names_only_the_environment_variable(driver, monkeypatch):
    _, calls = driver
    monkeypatch.delenv("TEST_DATABASE_DSN")
    plugin = PostgreSQLPlugin(dsn_env="TEST_DATABASE_DSN")
    with pytest.raises(RuntimeError, match="TEST_DATABASE_DSN"):
        plugin.initialize()
    assert not calls
    assert not plugin.available


def test_missing_driver_names_install_extra(monkeypatch):
    monkeypatch.setenv("TEST_DATABASE_DSN", "dbname=example")
    monkeypatch.setitem(sys.modules, "psycopg", None)
    plugin = PostgreSQLPlugin(dsn_env="TEST_DATABASE_DSN")
    with pytest.raises(RuntimeError) as error:
        plugin.initialize()
    assert (
        'pip install "PyOrchestrate[postgresql] @ '
        'git+https://github.com/giulio333/PyOrchestrate.git"'
    ) in str(error.value)
    assert not plugin.available


def test_connection_error_does_not_expose_dsn(driver, monkeypatch):
    stub, _ = driver
    dsn = "postgresql://test:secret-password@localhost/example"
    monkeypatch.setenv("TEST_DATABASE_DSN", dsn)

    def rejected(*args, **kwargs):
        raise stub.Error(f"Rejected DSN {dsn}")

    stub.connect = rejected
    plugin = PostgreSQLPlugin(dsn_env="TEST_DATABASE_DSN", required=True)
    with pytest.raises(RuntimeError, match="PostgreSQL connection failed") as error:
        plugin.initialize()
    assert plugin.required
    assert not plugin.available
    assert "secret-password" not in "".join(traceback.format_exception(error.value))


def test_without_settings_the_client_library_finds_them(driver):
    _, calls = driver
    plugin = PostgreSQLPlugin()
    plugin.initialize()
    assert calls == [("", 3, True, plugin.connection)]
    assert plugin.connection.parameters == {}


def test_connection_parameters_reach_the_driver(driver):
    _, calls = driver
    plugin = PostgreSQLPlugin(
        host="db", port=6432, sslmode="require", options="-c statement_timeout=5000"
    )
    plugin.initialize()
    assert calls[0][0] == ""
    assert plugin.connection.parameters == {
        "host": "db",
        "port": 6432,
        "sslmode": "require",
        "options": "-c statement_timeout=5000",
    }


def test_parameters_are_added_to_the_string_of_the_variable(driver):
    _, calls = driver
    plugin = PostgreSQLPlugin(dsn_env="TEST_DATABASE_DSN", application_name="worker")
    plugin.initialize()
    assert calls[0][0] == "dbname=example"
    assert plugin.connection.parameters == {"application_name": "worker"}


def test_password_is_read_from_its_variable_at_start(driver, monkeypatch):
    plugin = PostgreSQLPlugin(host="db", password_env="TEST_DATABASE_PASSWORD")
    monkeypatch.setenv("TEST_DATABASE_PASSWORD", "secret-password")
    plugin.initialize()
    assert plugin.connection.parameters == {
        "host": "db",
        "password": "secret-password",
    }
    assert "secret-password" not in repr(vars(plugin).get("parameters"))


def test_missing_password_names_its_variable(driver, monkeypatch):
    _, calls = driver
    monkeypatch.delenv("TEST_DATABASE_PASSWORD", raising=False)
    plugin = PostgreSQLPlugin(password_env="TEST_DATABASE_PASSWORD")
    with pytest.raises(RuntimeError, match="TEST_DATABASE_PASSWORD"):
        plugin.initialize()
    assert not calls


@pytest.mark.parametrize(
    "parameters",
    [{"password": "secret"}, {"autocommit": False}, {"conninfo": "x"}],
)
def test_parameters_the_plugin_sets_itself_are_refused(parameters):
    with pytest.raises(ValueError, match=next(iter(parameters))):
        PostgreSQLPlugin(**parameters)


def test_parameters_are_plain_values():
    with pytest.raises(ValueError, match="row_factory"):
        PostgreSQLPlugin(row_factory=print)  # type: ignore[arg-type]


def test_connection_error_names_the_parameters_and_no_value(driver):
    stub, _ = driver

    def rejected(*args, **kwargs):
        raise stub.Error(f"Rejected {kwargs}")

    stub.connect = rejected
    plugin = PostgreSQLPlugin(hots="private-host")
    with pytest.raises(RuntimeError, match="hots") as error:
        plugin.initialize()
    assert "private-host" not in "".join(traceback.format_exception(error.value))


class WaitingDatabaseAgent(BaseThreadAgent):
    def execute(self):
        self.control_events.stop_event.wait(5)


class FinishingDatabaseAgent(BaseThreadAgent):
    def execute(self):
        super().execute()
        assert self.plugin.db.connection.parameters["host"] == "db"


def test_thread_agents_own_independent_connections(driver):
    first, second = (
        WaitingDatabaseAgent(
            plugin=WaitingDatabaseAgent.Plugin(
                db=PostgreSQLPlugin(dsn_env="TEST_DATABASE_DSN", required=True)
            )
        )
        for _ in range(2)
    )
    first.start()
    second.start()
    try:
        assert first.state_events.ready_event.wait(3)
        assert second.state_events.ready_event.wait(3)
        first_connection = first.plugin.db.connection
        second_connection = second.plugin.db.connection
        assert first_connection is not second_connection
        first.control_events.stop_event.set()
        first.join(3)
        assert not first.is_alive()
        assert first_connection.close_calls == 1
        assert second_connection.close_calls == 0
    finally:
        for agent in (first, second):
            agent.control_events.stop_event.set()
            agent.join(5)
    assert second_connection.close_calls == 1


def test_a_job_gets_a_plugin_with_parameters(driver):
    plugin = FinishingDatabaseAgent.Plugin(
        db=PostgreSQLPlugin(host="db", dbname="app", required=True)
    )
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    try:
        engine.apply(
            JobSpec("query", AgentTemplate(FinishingDatabaseAgent, plugin=plugin))
        )
        engine.join()
    finally:
        engine.shutdown()
    assert engine.workload("query").result is OutcomeKind.SUCCEEDED
