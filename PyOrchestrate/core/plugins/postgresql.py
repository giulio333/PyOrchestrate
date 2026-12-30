"""A PostgreSQL connection owned by an agent."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from PyOrchestrate._install import install_command
from PyOrchestrate.core.plugins.plugin_protocols import PluginProtocol

if TYPE_CHECKING:
    from psycopg import Connection

# Arguments of psycopg.connect() that the plugin sets, or keeps out of the code.
_RESERVED = ("autocommit", "conninfo", "password")


class PostgreSQLPlugin(PluginProtocol):
    """Provide one synchronous psycopg connection for an agent instance.

    What is not given comes from where PostgreSQL's client library looks for it:
    the `PG*` environment variables, such as `PGHOST` and `PGPASSWORD`, and the
    `~/.pgpass` file.

    Queries run in autocommit mode unless the agent starts an explicit
    transaction with `connection.transaction()`. The connection timeout
    applies per host and libpq enforces a minimum of two seconds.

    Args:
        dsn_env: Environment variable that holds a connection string, read at
            startup. The parameters below override what it says.
        password_env: Environment variable that holds the password, read at
            startup.
        required: Whether the agent fails to start without a connection. None,
            the default, leaves the class attribute in charge: False unless a
            subclass says otherwise.
        connect_timeout: Seconds to wait for each host.
        **parameters: Connection parameters of PostgreSQL, such as `host`,
            `port`, `dbname`, `user` or `sslmode`. A password is refused: it
            belongs outside the code.
    """

    def __init__(
        self,
        *,
        dsn_env: str | None = None,
        password_env: str | None = None,
        required: bool | None = None,
        connect_timeout: int = 3,
        **parameters: str | int,
    ) -> None:
        if connect_timeout < 1:
            raise ValueError("connect_timeout must be positive")
        for name, value in parameters.items():
            if name in _RESERVED:
                raise ValueError(f"{name} cannot be a connection parameter")
            if not isinstance(value, (str, int)):
                raise ValueError(f"{name} must be a string or an integer")
        self.dsn_env = dsn_env
        self.password_env = password_env
        if required is not None:
            self.required = required
        self.connect_timeout = connect_timeout
        self.parameters = parameters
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

        dsn = ""
        if self.dsn_env is not None:
            dsn = _from_environment(self.dsn_env, "a PostgreSQL connection string")
        parameters: dict[str, Any] = dict(self.parameters)
        if self.password_env is not None:
            parameters["password"] = _from_environment(
                self.password_env, "the database password"
            )

        try:
            import psycopg
        except ImportError:
            raise RuntimeError(
                "PostgreSQLPlugin requires the 'postgresql' extra: "
                f"{install_command('postgresql')}"
            ) from None

        try:
            self._connection = psycopg.connect(
                dsn,
                connect_timeout=self.connect_timeout,
                autocommit=True,
                **parameters,
            )
        except psycopg.Error as error:
            # Driver messages can contain values, so only names are reported.
            given = ", ".join(self.parameters)
            detail = f"; parameters given: {given}" if given else ""
            raise RuntimeError(
                f"PostgreSQL connection failed ({type(error).__name__}){detail}"
            ) from None

    def finalize(self) -> None:
        connection = self._connection
        self._connection = None
        if connection is not None:
            connection.close()


def _from_environment(name: str, content: str) -> str:
    value = os.environ.get(name)
    if not value or not value.strip():
        raise RuntimeError(f"Set {name} to {content}")
    return value
