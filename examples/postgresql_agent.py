"""Query PostgreSQL with an agent-owned connection.

Run with `uv run --extra postgresql python -m examples.postgresql_agent`
after setting PYORCHESTRATE_POSTGRES_DSN. Use --optional to allow the agent
to start and log a fallback message if PostgreSQL is unavailable.

For a local test server, initialize a temporary PostgreSQL cluster with
`initdb` and SCRAM authentication, then start it with `pg_ctl` bound to
127.0.0.1 on an unused port. Use a PostgreSQL connection string with the
host, port, user, database and a path to a private password file.
For the integration tests, set PYORCHESTRATE_TEST_POSTGRES_DSN to the same
connection string and run:
`uv run --extra postgresql pytest -q test/test_postgresql_integration.py`.
"""

import argparse

from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.plugins.postgresql import PostgreSQLPlugin


class ReadDatabaseAgent(BaseThreadAgent):
    class Plugin(BaseThreadAgent.Plugin):
        db: PostgreSQLPlugin

    def execute(self) -> None:
        db = self.plugin.db
        if not db.available:
            self.logger.info("Continuing without PostgreSQL")
            return

        row = db.connection.execute("SELECT %s::int", (42,)).fetchone()
        self.logger.info(f"PostgreSQL returned {row}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--optional", action="store_true")
    args = parser.parse_args()
    agent = ReadDatabaseAgent(
        plugin=ReadDatabaseAgent.Plugin(
            db=PostgreSQLPlugin(
                dsn_env="PYORCHESTRATE_POSTGRES_DSN", required=not args.optional
            )
        )
    )
    agent.start()
    agent.join()


if __name__ == "__main__":
    main()
