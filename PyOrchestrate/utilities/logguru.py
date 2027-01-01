"""
This module defines the `LoggerFactory` class, which creates and manages
custom loggers built on Loguru.

**Loguru** is a Python logging library that considerably simplifies log
handling. One of its core concepts is the *sink*, a destination for log
messages such as a file, the console or another stream. Sinks define where and
how messages are emitted, and support features like file rotation,
compression, filters and custom formatting.

`LoggerFactory` uses those concepts to:

- Remove the default logger and add a console sink with a specific format.
- Manage individual file sinks per log identifier, with rotation and
  compression.
- Provide a thread-safe way to create and retrieve loggers configured for the
  different components of an application.
"""

from collections import Counter
from loguru import logger
import os
import re
import sys
import traceback
from typing import TYPE_CHECKING, Any, Dict, Literal
import threading
from pathlib import Path

from PyOrchestrate.utilities.names import short_agent, without_controls

if TYPE_CHECKING:
    from loguru import Record


def _from_an_agent(record: "Record") -> bool:
    """Whether a message is for who runs the agents: theirs, or something wrong.

    The module that wrote it tells, not the name of the logger: the framework writes
    with the logger of the agent too.
    """
    internal = (record["name"] or "").startswith("PyOrchestrate.")
    return not internal or record["level"].no >= logger.level("WARNING").no


# What loguru would read as a color, as in its own documentation. A backslash before it
# makes it plain text, and another one before that takes it back.
_MARKUP = re.compile(r"(\\*)(</?(?:[fb]g\s)?[^<>\s{}]*>)")


def _literal(text: str) -> str:
    """Return a text to put in a format of loguru, to be shown as it is."""
    plain = _MARKUP.sub(
        lambda found: f"{found[1] * 2}\\{found[2]}", without_controls(text)
    )
    return plain.replace("{", "{{").replace("}", "}}")


def _agent_format(record: "Record") -> str:
    """Return the format of one message: time, level, agent, as ``logs`` shows them.

    What the agent wrote is already in it: it must not act on the terminal.
    """
    number = record["level"].no
    tones = ((40, "red"), (30, "yellow"), (20, "blue"), (0, "dim"))
    tone = next((name for least, name in tones if number >= least), "dim")
    # A program may write with loguru itself, which has no name of an agent.
    name = short_agent(str(record["extra"].get("name") or record["name"]))
    name = name.ljust(LoggerFactory._console_width)
    text = record["message"]
    if (error := record["exception"]) is not None:
        told = traceback.format_exception(error.type, error.value, error.traceback)
        text = f"{text}\n{''.join(told).rstrip()}"
    # The other lines go under the first one: time, level and the spaces take 20 columns.
    message = _literal(text).replace("\n", "\n" + " " * (22 + len(name)))
    if number < 20:
        message = f"<dim>{message}</dim>"
    return (
        f"<dim>{{time:HH:mm:ss}}</dim>  <{tone}>{{level: <8}}</{tone}>  "
        f"<dim>{_literal(name)}</dim>  {message}\n"
    )


def _colors(style: str) -> bool:
    """Whether the console has colors. In a program they are always there."""
    if style == "full":
        return True
    return sys.stderr.isatty() and not os.environ.get("NO_COLOR")


class LoggerFactory:
    """
    Factory that creates and manages custom loggers using Loguru.

    Attributes:
        _sinks (Dict[str, int]): Map of sink IDs.
        _initialized (bool): Whether the logger has been initialized.
        _lock (threading.Lock): Lock guaranteeing thread-safe access to sinks.
        rotation_default (str): Default rotation frequency for log files.
        retention_default (str): Default retention period for log files.
        compression_default (str): Default compression type for log files.
        log_path_default (Path | str | None): Default directory for log files.
            None is `logs` in the working directory.
        to_file_default (bool): Whether the loggers write a log file.
        _console (str): What the console shows: `full`, or for `pyorchestrate run`
            `agents`, without the messages of the framework, and `verbose`, with them.
            These two have colors only on a terminal.
        _console_width (int): Columns for the names of the agents, with `agents`.
    """

    _sinks: Dict[str, int] = {}
    _users: Counter[int] = Counter()
    _initialized: bool = False
    _lock = threading.Lock()

    prod_format: str = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level: <8}</level> | "
        "<level><cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan></level> - "
        "<level>{elapsed}</level> | "
        "{extra[name]} | "
        "<level>{message}</level>"
    )

    dev_format: str = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level: <8}</level> | "
        "{extra[name]} | "
        "<level>{message}</level>"
    )

    rotation_default: str = "00:00"
    retention_default: str = "7 days"
    compression_default: str = "zip"
    log_path_default: Path | str | None = None
    to_file_default: bool = True
    _console: Literal["full", "verbose", "agents"] = "full"
    _console_width: int = 0

    @classmethod
    def set_defaults(
        cls,
        rotation: str | None = None,
        retention: str | None = None,
        compression: str | None = None,
        log_path: str | Path | None = None,
        to_file: bool | None = None,
    ):
        """
        Sets the default values for rotation, retention, compression and log_path,
        and whether there are log files at all.
        A value that is not given stays as it is.

        They apply to the loggers created from now on, by the orchestrator and by
        its agents. An agent in a process of its own takes the values in force
        when it starts, whatever the start method, and so do the agents of a
        `PoolAgent`. A file that is already open keeps its settings.

        Args:
            rotation (str): Rotation frequency for log files.
            retention (str): Retention period for log files.
            compression (str): Compression type for log files.
            log_path (str | Path): Directory where log files are written.
            to_file (bool): False to write no log file and create no directory:
                the messages go only to the console, and to the clients that read
                the logs from the orchestrator.
        """
        if rotation is not None:
            cls.rotation_default = rotation
        if retention is not None:
            cls.retention_default = retention
        if compression is not None:
            cls.compression_default = compression
        if log_path is not None:
            cls.log_path_default = log_path
        if to_file is not None:
            cls.to_file_default = to_file

    @classmethod
    def create_logger(
        cls,
        log_identifier: str,
        logger_name: str,
        level: str | int = "INFO",
        rotation: str | None = None,
        retention: str | None = None,
        compression: str | None = None,
        log_path: str | Path | None = None,
    ):
        """
        Creates a new `logger`, or returns an existing one. It has a file of its
        own, unless `set_defaults(to_file=False)` was called.
        A logged exception has its traceback, without the values of the variables.

        Args:
            log_identifier (str): Unique identifier for the logger (for example
                the `thread` name).
            logger_name (str): Logger name, included in the message format.
            level (str | int): Log level: a loguru level name, or its number.
            rotation (str): Rotation frequency for log files.
            retention (str): Retention period for log files.
            compression (str): Compression type for log files.
            log_path (str | Path): Directory where log files are written. Without
                one, here or in the defaults, it is `logs` in the working directory
                of the moment.

        Returns:
            The configured logger.
        """
        # A logger handed to the caller owns its file until close_all().
        log, _ = cls._acquire(
            log_identifier,
            logger_name,
            level,
            rotation,
            retention,
            compression,
            log_path,
        )
        return log

    @classmethod
    def _acquire(
        cls,
        log_identifier: str,
        logger_name: str,
        level: str | int,
        rotation: str | None = None,
        retention: str | None = None,
        compression: str | None = None,
        log_path: str | Path | None = None,
    ):
        with cls._lock:
            if not cls._initialized:
                # Drop the default logger
                logger.remove()
                # Add a console sink
                agents = cls._console == "agents"
                logger.add(
                    sys.stderr,
                    format=_agent_format if agents else cls.dev_format,
                    filter=_from_an_agent if agents else None,
                    level=level,
                    colorize=_colors(cls._console),
                    backtrace=True,
                    diagnose=False,  # As for the file, below.
                )
                cls._initialized = True

            log = logger.bind(file=log_identifier, name=logger_name)
            if log_identifier in cls._sinks:
                sink_id = cls._sinks[log_identifier]
                cls._users[sink_id] += 1
                return log, (log_identifier, sink_id)
            if not cls.to_file_default:
                return log, None

            if log_path:
                file_name = Path(log_path) / f"{log_identifier}.log"
            elif cls.log_path_default:
                file_name = Path(cls.log_path_default) / f"{log_identifier}.log"
            else:
                logs_dir = Path.cwd() / "logs"
                file_name = logs_dir / f"{log_identifier}.log"

            try:
                sink_id = logger.add(
                    file_name,
                    rotation=rotation or cls.rotation_default,
                    retention=retention or cls.retention_default,
                    compression=compression or cls.compression_default,
                    filter=lambda record: record["extra"].get("file") == log_identifier,
                    format=cls.dev_format,
                    level=level,
                    # It is on by default, and writes the values of the variables
                    # beside a traceback: they may be secrets.
                    diagnose=False,
                )
                cls._sinks[log_identifier] = sink_id
            except Exception as e:
                logger.error(f"Failed to add sink for {log_identifier}: {e}")
                raise

            cls._users[sink_id] = 1
            return log, (log_identifier, sink_id)

    @classmethod
    def _release(cls, log_identifier: str, sink_id: int) -> None:
        with cls._lock:
            # close_all() may have run and another file opened under the same name.
            if cls._sinks.get(log_identifier) != sink_id:
                return
            cls._users[sink_id] -= 1
            if cls._users[sink_id]:
                return
            del cls._users[sink_id]
            del cls._sinks[log_identifier]
            try:
                logger.remove(sink_id)
            except ValueError:
                pass  # The application already called logger.remove().

    @classmethod
    def close_all(cls) -> None:
        """
        Closes every `sink`.
        """
        with cls._lock:
            logger.remove()
            cls._sinks.clear()
            cls._users.clear()
            cls._initialized = False


class _LoggerDefaults:
    """
    Carries the defaults of `LoggerFactory` into a spawned process.

    A spawned process imports `LoggerFactory` again, with the built-in values.
    An object of this class has no state: pickled, it takes the defaults of the
    process that pickles it, and sets them in the one that loads it.
    """

    _names = (
        "rotation_default",
        "retention_default",
        "compression_default",
        "log_path_default",
        "to_file_default",
        "_console",
        "_console_width",
    )

    def __getstate__(self) -> dict[str, Any]:
        return {name: getattr(LoggerFactory, name) for name in self._names}

    def __setstate__(self, state: dict[str, Any]) -> None:
        for name, value in state.items():
            setattr(LoggerFactory, name, value)


# A process forked while another thread creates its logger would inherit a lock
# that nobody releases. Loguru guards its own locks in the same way: registered
# after them, this one is taken first, in the order `create_logger` uses.
if hasattr(os, "register_at_fork"):  # Not on Windows, which has no fork.
    os.register_at_fork(
        before=LoggerFactory._lock.acquire,
        after_in_parent=LoggerFactory._lock.release,
        after_in_child=LoggerFactory._lock.release,
    )
