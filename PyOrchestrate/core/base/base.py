import difflib
import inspect
import logging
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, ClassVar, TypeAlias, dataclass_transform, final

from loguru import logger

from PyOrchestrate.utilities.logguru import LoggerFactory
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.core.utilities.validation import (
    _ValidationResult,
    ValidationPolicy,
    ConfigValidationError,
    ConfigValidationWarning,
)


def _logging_level(name: str) -> str | int:
    """
    Resolve the level of a `LoggerConfig`.

    Args:
        name: Level name, in any case.

    Returns:
        The name, when loguru knows it. Otherwise the level the standard library
        gives to it, as for `WARN`, or `DEBUG`.
    """
    name = name.upper()
    try:
        return logger.level(name).name
    except ValueError:
        return getattr(logging, name, "DEBUG")


# Deep enough for a config holding a config holding a value, and a hard stop
# for anything self-referential.
_MAX_SERIALIZATION_DEPTH = 5


def _is_setting(value: Any) -> bool:
    """
    Tell a configuration value from something merely defined on the class.

    Methods, descriptors and nested classes live in the same `__dict__` as the
    settings and are not part of the configuration.
    """
    if inspect.isroutine(value) or inspect.isclass(value):
        return False
    return not isinstance(value, (classmethod, staticmethod, property))


def _as_serializable(value: Any, depth: int = 0) -> Any:
    """
    Render a configuration value in a form `json.dumps` can handle.

    `to_dict()` is sent over ZeroMQ to the CLI and serialized into the web
    interface's JSON, so a value it cannot encode fails the whole `ps` response,
    not just its own field.

    Args:
        value: Configuration value to render.
        depth: Current nesting level, to stop on a self-referential value.

    Returns:
        A JSON-encodable rendering of `value`, falling back to `str()`.
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value

    if isinstance(value, Enum):
        return _as_serializable(value.value, depth + 1)

    if depth >= _MAX_SERIALIZATION_DEPTH:
        return str(value)

    if is_dataclass(value) and not isinstance(value, type):
        return {
            key: _as_serializable(item, depth + 1)
            for key, item in asdict(value).items()
        }

    if isinstance(value, dict):
        return {
            str(key): _as_serializable(item, depth + 1) for key, item in value.items()
        }

    if isinstance(value, (list, tuple, set, frozenset)):
        return [_as_serializable(item, depth + 1) for item in value]

    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _as_serializable(to_dict(), depth + 1)
        except Exception:
            return str(value)

    # A plain settings object, such as ValidationPolicy: its public attributes
    # say more than the default repr, which is only a memory address.
    attributes = getattr(value, "__dict__", None)
    if attributes:
        public = {
            key: _as_serializable(item, depth + 1)
            for key, item in attributes.items()
            if not key.startswith("_")
        }
        if public:
            return public

    return str(value)


def _refuse_undeclared(config_type: type, name: str) -> None:
    """
    Check that a Config class, or one of its bases, declares a setting.

    Args:
        config_type: The Config class.
        name: The setting, as an attribute or only as an annotation.

    Raises:
        TypeError: If no class declares it, with the closest name if there is one.
    """
    settings: list[str] = []
    for cls in config_type.__mro__:
        annotations = inspect.get_annotations(cls)
        if name in vars(cls) or name in annotations:
            return
        settings += annotations
        settings += [key for key, value in vars(cls).items() if _is_setting(value)]

    public = [key for key in settings if not key.startswith("_")]
    close = difflib.get_close_matches(name, public, n=1)
    if close:
        raise TypeError(f"unknown setting {name!r}, did you mean {close[0]!r}?")
    raise TypeError(
        f"unknown setting {name!r}: {config_type.__qualname__} does not declare it"
    )


@dataclass_transform(kw_only_default=True)
class _Settings:
    """
    Tells type checkers that the fields of a `Config` are its arguments.

    They then check the names and the types passed to the constructor, and editors
    suggest them. It does nothing at runtime. It is a class of its own because type
    checkers do not take the attributes of the marked class for fields.
    """


class BaseClassConfig(_Settings):
    """
    Base class for configuration settings.

    Attributes:
        logger_config (LoggerConfig): Configuration for the logger component.
        validation_policy (ValidationPolicy): Policy for managing validation.

    Notes:
        Default configuration values are stored as class attributes. These defaults can be:
        - Overridden in derived classes
        - Modified through constructor arguments
        - Extended with user-defined attributes, which a derived class declares

        The constructor raises `TypeError` for an argument that neither the class
        nor its bases declare, as an attribute or as an annotation.

    Examples:
        Create a custom configuration by subclassing BaseClass.Config:

        >>> class Config(BaseClass.Config):
        ...     logger_config = LoggerConfig(level="DEBUG")
        >>> default_config = Config()
        >>> custom_config = Config(logger_config=LoggerConfig(level="INFO"))
    """

    logger_config: LoggerConfig = LoggerConfig()
    validation_policy: ValidationPolicy = ValidationPolicy()

    _config_checks: ClassVar[
        tuple[tuple[Callable[..., bool], _ValidationResult], ...]
    ] = ()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if inspect.isroutine(inspect.getattr_static(cls, "validate", None)):
            raise TypeError(
                f"{cls.__qualname__}.validate() has been removed. "
                "Declare configuration rules with @check."
            )

        rules: dict[str, tuple[Callable[..., bool], _ValidationResult]] = {}
        # Read the least specific classes first so the effective Python MRO wins.
        for base in reversed(cls.__mro__):
            for name, method in vars(base).items():
                result = (
                    getattr(method, "_config_check", None)
                    if inspect.isfunction(method)
                    else None
                )
                if isinstance(result, _ValidationResult):
                    rules[name] = (method, result)
                else:
                    rules.pop(name, None)

        for name in ("_validate", "_config_checks"):
            if name in rules:
                raise TypeError(
                    f"{cls.__qualname__}.{name} is reserved for configuration "
                    "validation. Choose another @check method name."
                )
        cls._config_checks = tuple(rules.values())

    def __init__(
        self,
        logger_config: LoggerConfig | None = None,
        validation_policy: ValidationPolicy | None = None,
        **kwargs,
    ):
        if logger_config is not None:
            self.logger_config = logger_config

        if validation_policy is not None:
            self.validation_policy = validation_policy

        for name, value in kwargs.items():
            _refuse_undeclared(type(self), name)
            setattr(self, name, value)

    def _validate(self) -> list[_ValidationResult]:
        """Run the declared rules and apply the configured validation policy."""
        results = [
            result
            for method, result in type(self)._config_checks
            if method(self) is not True
        ]
        if results:
            raise_type = self.validation_policy.should_raise(results)
            if raise_type == "error":
                raise ConfigValidationError(
                    "Validation failed", results, type(self).__name__
                )
            if raise_type == "warning":
                raise ConfigValidationWarning(
                    "Validation warnings", results, type(self).__name__
                )
        return results

    def to_dict(self) -> dict:
        """
        Convert the configuration to a dictionary.

        Notes:
            The result is built in the order attributes actually resolve:
            inherited class defaults first, then the ones the leaf class
            overrides, then the values set on the instance, by the constructor
            or later.

            Reading only `self.__class__.__dict__` would leave out every
            inherited default, which `pyorchestrate ps` and `GET /api/agents`
            print.

            Values are rendered JSON-encodable, because that is what both
            consumers do with them.

        Returns:
            dict: Dictionary representation of the configuration.
        """
        result: dict[str, Any] = {}

        # Reversed MRO, so a subclass default overrides the base one.
        for klass in reversed(type(self).__mro__):
            for key, value in vars(klass).items():
                if not key.startswith("_") and _is_setting(value):
                    result[key] = value

        for key, value in self.__dict__.items():
            if not key.startswith("_"):
                result[key] = value

        return {key: _as_serializable(value) for key, value in result.items()}

    def __str__(self):
        return f"<{self.__class__.__name__} {self.__dict__}>"

    if TYPE_CHECKING:
        # An agent that does not declare `config: Config` reads its own fields
        # through this class, where a type checker would not find them.
        def __getattr__(self, name: str) -> Any: ...


class BaseClassPlugin:
    """
    Base class for plugins.

    Can be used to store Plugin objects.

    This class automatically handles plugin attributes defined as class attributes
    and allows overriding them via constructor kwargs, eliminating the need for
    explicit __init__ implementations in derived classes.

    Example:
        ```python
        class MyPlugin(BaseClassPlugin):
            # Define default plugins as class attributes
            zmq: ZeroMQPubSub = ZeroMQPubSub("tcp://*:5555", zmq.PUB)
            heartbeat: HeartbeatPlugin | None = None

        # Use defaults
        plugin1 = MyPlugin()

        # Override specific plugins
        plugin2 = MyPlugin(heartbeat=HeartbeatPlugin())
        ```
    """

    def __init__(
        self,
        **kwargs,
    ):
        # An instance attribute hides the default of the class.
        for name, value in kwargs.items():
            setattr(self, name, value)

    def __str__(self):
        return f"<{self.__class__.__name__} {self.__dict__}>"

    if TYPE_CHECKING:
        # As in `BaseClassConfig`, for the plugins of an agent.
        def __getattr__(self, name: str) -> Any: ...


class BaseClass:
    """
    Base class providing core functionality.

    Features:
        - Configured through a type-safe configuration object
        - Built-in logging support
        - Extensible through inheritance
    """

    # Annotated as aliases rather than left as plain assignments so that a type
    # checker accepts `class Config(Parent.Config)` in user code: mypy reads a
    # bare `Config = BaseClassConfig` as a variable, and rejects a variable as a
    # base class. The assignment, and with it every runtime lookup, is unchanged.
    Config: TypeAlias = BaseClassConfig
    Plugin: TypeAlias = BaseClassPlugin

    start_time: float

    def __init__(self, **kwargs):
        """
        Initialize the shared extension state.

        Concrete subclasses are responsible for initializing their ``config``,
        ``plugin``, and ``name`` attributes before using the common helpers
        provided by this class.

        Args:
            **kwargs: Additional attributes exposed on the instance.
        """
        # store user-defined attributes
        self._custom_attr: dict[str, Any] = kwargs
        self._pyorchestrate_log_file: tuple[str, int] | None = None

    def setup_logger(self):
        """
        Initialize the logger instance.

        The logger is configured using settings from config.logger_config.
        If a logger is already set up, this method has no effect.
        """

        if hasattr(self, "logger"):
            return

        logger_cfg = self.config.logger_config
        log_name = logger_cfg.filename or self.name

        self.logger, self._pyorchestrate_log_file = LoggerFactory._acquire(
            log_identifier=log_name,
            logger_name=log_name,
            level=_logging_level(logger_cfg.level),
        )

    def _release_log_file(self) -> None:
        if self._pyorchestrate_log_file is not None:
            LoggerFactory._release(*self._pyorchestrate_log_file)
            self._pyorchestrate_log_file = None

    @final
    def validate_config(self):
        """
        @final

        Validates the configuration.

        Notes:
            This method is called during initialization to validate the configuration.
            If the configuration is invalid, a `ConfigValidationError` is raised.
            If the configuration has warnings, a `ConfigValidationWarning` is raised.

        Warning:
            Declare custom rules with `@check` on methods of the `Config` class.

        Raises:
            ConfigValidationError: If the configuration is invalid.
            ConfigValidationWarning: If the configuration has warnings.
        """
        try:
            self.config._validate()
        except ConfigValidationError as e:
            self.logger.error(e)
            raise e
        except ConfigValidationWarning as w:
            self.logger.warning(w)
        self.logger.debug("Self configuration validated.")

    def __getattr__(self, key: str) -> Any:
        try:
            custom_attr = object.__getattribute__(self, "_custom_attr")
        except AttributeError:
            custom_attr = {}
        if key in custom_attr:
            return custom_attr[key]
        return object.__getattribute__(self, key)
