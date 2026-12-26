"""Opt-in tests against a local PostgreSQL server.

Set PYORCHESTRATE_TEST_POSTGRES_DSN to a test database using password
authentication (SCRAM), then run pytest with the postgresql extra installed.
"""

import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import pytest

from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.plugins.postgresql import PostgreSQLPlugin
from test.test_attempt_outcomes import RecordingWriter, assert_outcome

DSN_ENV = "PYORCHESTRATE_TEST_POSTGRES_DSN"


@pytest.fixture
def postgres_dsn():
    dsn = os.environ.get(DSN_ENV)
    if not dsn:
        pytest.skip(f"Set {DSN_ENV} to run PostgreSQL integration tests")
    return dsn


class QueryThread(BaseThreadAgent):
    def execute(self):
        self.open_connection = self.plugin.db.connection
        self.row = self.open_connection.execute("SELECT 1").fetchone()


class QueryProcess(BaseProcessAgent):
    def execute(self):
        row = self.plugin.db.connection.execute("SELECT 1").fetchone()
        self.result_path.write_text(
            f"{os.getpid()}|{multiprocessing.get_start_method()}|{row}"
        )


class OptionalQueryThread(BaseThreadAgent):
    def execute(self):
        self.fallback = not self.plugin.db.available


def test_query_and_shutdown(postgres_dsn, tmp_path):
    plugin = PostgreSQLPlugin(dsn_env=DSN_ENV, required=True)
    path = tmp_path / "outcome"
    agent = QueryThread(
        plugin=QueryThread.Plugin(db=plugin),
        outcome_writer=RecordingWriter(path),
    )
    agent.start()
    assert_outcome(agent, path, "succeeded")
    assert agent.row == (1,)
    assert agent.open_connection.closed
    assert not plugin.available


def test_query_in_spawned_agent(postgres_dsn, tmp_path):
    subprocess.run(
        [sys.executable, "-m", "test.test_postgresql_integration", str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=20,
    )


@pytest.mark.parametrize("required", [True, False])
def test_bad_password_respects_required(postgres_dsn, tmp_path, monkeypatch, required):
    from psycopg.conninfo import make_conninfo

    monkeypatch.setenv(DSN_ENV, make_conninfo(postgres_dsn, password="wrong-password"))
    plugin = PostgreSQLPlugin(dsn_env=DSN_ENV, required=required)
    path = tmp_path / "outcome"
    agent = OptionalQueryThread(
        plugin=OptionalQueryThread.Plugin(db=plugin),
        outcome_writer=RecordingWriter(path),
    )
    agent.start()
    if required:
        assert_outcome(agent, path, "failed", "PostgreSQL connection failed")
        assert not agent.state_events.ready_event.is_set()
    else:
        assert_outcome(agent, path, "succeeded")
        assert agent.state_events.ready_event.is_set()
        assert agent.fallback


@pytest.mark.parametrize("listening", [False, True])
def test_unavailable_endpoint_finishes_within_timeout(
    postgres_dsn, tmp_path, monkeypatch, listening
):
    with socket.socket() as endpoint:
        endpoint.bind(("127.0.0.1", 0))
        port = endpoint.getsockname()[1]
        if listening:
            # Leave the TCP connection unanswered to exercise libpq's timeout.
            endpoint.listen()
        monkeypatch.setenv(
            DSN_ENV, f"host=127.0.0.1 port={port} dbname=postgres sslmode=disable"
        )
        plugin = PostgreSQLPlugin(dsn_env=DSN_ENV, required=True, connect_timeout=2)
        path = tmp_path / "outcome"
        agent = QueryThread(
            plugin=QueryThread.Plugin(db=plugin),
            outcome_writer=RecordingWriter(path),
        )
        started = time.monotonic()
        agent.start()
        assert_outcome(agent, path, "failed", "PostgreSQL connection failed")
        assert time.monotonic() - started < 7


def run_spawn_check(directory):
    multiprocessing.set_start_method("spawn")
    result_path, outcome_path = directory / "query", directory / "outcome"
    plugin = PostgreSQLPlugin(dsn_env=DSN_ENV, required=True)
    agent = QueryProcess(
        result_path=result_path,
        plugin=QueryProcess.Plugin(db=plugin),
        outcome_writer=RecordingWriter(outcome_path),
    )
    agent.start()
    assert_outcome(agent, outcome_path, "succeeded")
    assert result_path.read_text() == f"{agent.pid}|spawn|(1,)"
    assert not plugin.available


if __name__ == "__main__":
    run_spawn_check(Path(sys.argv[1]))
