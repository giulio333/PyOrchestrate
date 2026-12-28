"""Query PostgreSQL with an agent-owned connection.

Run with `uv run --extra postgresql python -m examples.single_file.plugins.postgresql_agent`
after setting PYORCHESTRATE_POSTGRES_DSN. The plugin is not required: without
a database the Job still runs, and says so in its log.

The orchestrator stays up (`RunMode.DAEMON`): stop it with Ctrl+C or
`uv run pyorchestrate shutdown`.

For a local test server, initialize a temporary PostgreSQL cluster with
`initdb` and SCRAM authentication, then start it with `pg_ctl` bound to
127.0.0.1 on an unused port. Use a PostgreSQL connection string with the
host, port, user, database and a path to a private password file.
For the integration tests, set PYORCHESTRATE_TEST_POSTGRES_DSN to the same
connection string and run:
`uv run --extra postgresql pytest -q test/test_postgresql_integration.py`.
"""

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.plugins.postgresql import PostgreSQLPlugin


class ReadDatabaseAgent(BaseThreadAgent):
    class Plugin(BaseThreadAgent.Plugin):
        db: PostgreSQLPlugin

    plugin: Plugin

    def execute(self) -> None:
        super().execute()
        db = self.plugin.db
        if not db.available:
            self.logger.info("Continuing without PostgreSQL")
            return

        row = db.connection.execute("SELECT %s::int", (42,)).fetchone()
        self.logger.info(f"PostgreSQL returned {row}")


def main() -> None:
    plugin = ReadDatabaseAgent.Plugin(
        db=PostgreSQLPlugin(
            dsn_env="PYORCHESTRATE_POSTGRES_DSN", required=False, connect_timeout=10
        )
    )
    orchestrator = Orchestrator(Orchestrator.Config(run_mode=RunMode.DAEMON))
    orchestrator.start()
    orchestrator.apply(
        JobSpec("read-database", AgentTemplate(ReadDatabaseAgent, plugin=plugin))
    )
    orchestrator.join()


if __name__ == "__main__":
    main()
