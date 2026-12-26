"""Connection ownership and error reporting without a PostgreSQL server."""

import sys
import traceback
from types import SimpleNamespace

import pytest

from PyOrchestrate.core.agent import BaseThreadAgent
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

    def connect(dsn, *, connect_timeout, autocommit):
        connection = Connection()
        calls.append((dsn, connect_timeout, autocommit, connection))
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
    with pytest.raises(RuntimeError, match=r"PyOrchestrate\[postgresql\]"):
        plugin.initialize()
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


class WaitingDatabaseAgent(BaseThreadAgent):
    def execute(self):
        self.control_events.stop_event.wait(5)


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
