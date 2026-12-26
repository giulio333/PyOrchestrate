"""A PostgreSQL connection owned by an agent."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from PyOrchestrate.core.plugins.plugin_protocols import PluginProtocol

if TYPE_CHECKING:
    from psycopg import Connection


class PostgreSQLPlugin(PluginProtocol):
    """Provide one synchronous psycopg connection for an agent instance.

    The DSN is read from the named environment variable during startup.
    Queries run in autocommit mode unless the agent starts an explicit
    transaction with `connection.transaction()`. The connection timeout
    applies per host and libpq enforces a minimum of two seconds.
    """

    def __init__(
        self, *, dsn_env: str, required: bool = False, connect_timeout: int = 3
    ) -> None:
        if connect_timeout < 1:
            raise ValueError("connect_timeout must be positive")
        self.dsn_env = dsn_env
        self.required = required
        self.connect_timeout = connect_timeout
        self._connection: Connection | None = None

    @property
    def available(self) -> bool:
        """Whether the plugin has a connection available for use."""
        return self._connection is not None and not self._connection.closed

    @property
    def connection(self) -> Connection:
        """Return the connection, or raise if the plugin is unavailable."""
        connection = self._connection
        if connection is None or connection.closed:
            raise RuntimeError("PostgreSQL connection is unavailable")
        return connection

    def initialize(self) -> None:
        if self.available:
            return

        dsn = os.environ.get(self.dsn_env)
        if not dsn or not dsn.strip():
            raise RuntimeError(f"Set {self.dsn_env} to a PostgreSQL connection string")

        try:
            import psycopg
        except ImportError:
            raise RuntimeError(
                "Install PyOrchestrate[postgresql] to use PostgreSQL"
            ) from None

        try:
            self._connection = psycopg.connect(
                dsn, connect_timeout=self.connect_timeout, autocommit=True
            )
        except psycopg.Error as error:
            # Driver messages can contain connection parameters.
            raise RuntimeError(
                f"PostgreSQL connection failed ({type(error).__name__})"
            ) from None

    def finalize(self) -> None:
        connection = self._connection
        self._connection = None
        if connection is not None:
            connection.close()
