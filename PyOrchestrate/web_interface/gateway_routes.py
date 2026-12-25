"""Exact hostname and path mappings for the HTTP gateway."""

from collections.abc import Iterable
from dataclasses import dataclass
from functools import partial
import re
from types import MappingProxyType
from typing import TypeVar

from PyOrchestrate.core.capabilities.service import valid_name

_HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOSTNAME = re.compile(rf"{_HOST_LABEL}(?:\.{_HOST_LABEL})*", re.ASCII | re.IGNORECASE)
_PATH_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")

_T = TypeVar("_T")


def as_tuple(value: list[_T] | tuple[_T, ...], name: str) -> tuple[_T, ...]:
    """Copy a list or a tuple. A string is refused: it would split into letters."""
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list or a tuple, not {value!r}")
    return tuple(value)


@dataclass(frozen=True, init=False)
class RouteSpec:
    """Expose some capabilities of a Service at one HTTP address.

    The address is a ``path`` or a ``hostname``: give exactly one of the two.
    Clients send it a ``POST`` with the name of the capability and its arguments.
    A ``GET`` lists what they can call there, without running anything.
    A Route that is not valid is refused when the gateway starts, or by
    ``Orchestrator.replace_routes()``.

    ```python
    RouteSpec("reports", path="/reports", capabilities=["summarize"])
    ```

    Args:
        service: Name of the Service to call, the one given to ``ServiceSpec``.
        capabilities: List or tuple with the names of the capabilities clients can
            call, at least one. The others stay hidden.
        hostname: Host name to answer at, such as ``"reports.example.com"``, without
            a port. Requests go to its ``/``.
        path: Path to answer at, such as ``"/reports"``. It must match exactly,
            upper and lower case included.
        side_effect_capabilities: List or tuple with the names, among
            ``capabilities``, that clients can call even though they are declared
            with ``side_effects=True``. The gateway then needs a token: see
            ``GatewayConfig.auth_token_env``.

    Raises:
        ValueError: If a group of names is not a list or a tuple.
    """

    service: str
    capabilities: tuple[str, ...]
    hostname: str | None = None
    path: str | None = None
    side_effect_capabilities: tuple[str, ...] = ()

    # Written by hand to accept lists while the fields stay tuples.
    def __init__(
        self,
        service: str,
        *,
        capabilities: list[str] | tuple[str, ...],
        hostname: str | None = None,
        path: str | None = None,
        side_effect_capabilities: list[str] | tuple[str, ...] = (),
    ) -> None:
        effects = as_tuple(side_effect_capabilities, "side_effect_capabilities")
        # The class is frozen, so a plain assignment would raise.
        store = partial(object.__setattr__, self)
        store("service", service)
        store("capabilities", as_tuple(capabilities, "capabilities"))
        store("hostname", hostname)
        store("path", path)
        store("side_effect_capabilities", effects)


@dataclass(frozen=True, init=False)
class GatewayConfig:
    """Let HTTP clients call the Services of an orchestrator.

    Pass it as ``gateway`` to ``Orchestrator.Config``: the orchestrator opens the
    address when it starts and closes it when it stops. It needs the ``web`` extra.

    ```python
    GatewayConfig(
        routes=[
            RouteSpec("reports", path="/reports", capabilities=["summarize"]),
        ],
        port=8080,
    )
    ```

    Args:
        routes: List or tuple of the Routes to serve. It can be empty, to add them
            later with ``Orchestrator.replace_routes()``.
        host: Address to listen on. The default is reachable from this machine
            only; ``"0.0.0.0"`` listens on every IPv4 interface.
        port: Port to listen on. With 0 the system chooses a free one, which
            ``Orchestrator.gateway_address`` tells after the start.
        timeout: Seconds a request may take before the client gets a 504.
        auth_token_env: Name of the environment variable that holds the bearer
            token, not the token itself. When it is set, every request to a Route
            must send the token. None asks for no token.

    Raises:
        ValueError: If ``routes`` is not a list or a tuple, or if ``host``, ``port``
            or ``auth_token_env`` is not valid.
    """

    routes: tuple[RouteSpec, ...]
    host: str = "127.0.0.1"
    port: int = 8001
    timeout: float = 5.0
    auth_token_env: str | None = None

    # Written by hand to accept a list while the field stays a tuple.
    def __init__(
        self,
        *,
        routes: list[RouteSpec] | tuple[RouteSpec, ...],
        host: str = "127.0.0.1",
        port: int = 8001,
        timeout: float = 5.0,
        auth_token_env: str | None = None,
    ) -> None:
        if not valid_name(host):
            raise ValueError("Invalid gateway bind host")
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Invalid gateway bind port")
        if auth_token_env is not None and not valid_name(auth_token_env):
            raise ValueError("Invalid gateway token environment variable name")
        # The class is frozen, so a plain assignment would raise.
        store = partial(object.__setattr__, self)
        store("routes", as_tuple(routes, "routes"))
        store("host", host)
        store("port", port)
        store("timeout", timeout)
        store("auth_token_env", auth_token_env)


def _normalize_hostname(value: str) -> str:
    name = value.removesuffix(".")
    if len(name) > 253 or not _HOSTNAME.fullmatch(name):
        raise ValueError("Invalid hostname")
    return name.lower()


def normalize_request_host(value: str) -> str:
    host, sep, port = value.partition(":")
    if sep and (
        not 1 <= len(port) <= 5
        or not port.isascii()
        or not port.isdecimal()
        or not 1 <= int(port) <= 65535
    ):
        raise ValueError("Invalid Host port")
    return _normalize_hostname(host)


def _path_key(value: str) -> bytes:
    if value != "/" and (
        not value.startswith("/")
        or any(
            segment in (".", "..") or not _PATH_SEGMENT.fullmatch(segment)
            for segment in value[1:].split("/")
        )
    ):
        raise ValueError("Invalid Route path")
    return value.encode("ascii")


def _valid_capabilities(names: tuple[str, ...]) -> bool:
    return (
        isinstance(names, tuple)
        and all(valid_name(name) for name in names)
        and len(set(names)) == len(names)
    )


class RouteTable:
    """Read-only indexes for Routes validated at app creation."""

    def __init__(self, routes: Iterable[RouteSpec]) -> None:
        hosts: dict[str, RouteSpec] = {}
        paths: dict[bytes, RouteSpec] = {}
        for route in routes:
            if not isinstance(route, RouteSpec) or not valid_name(route.service):
                raise ValueError("Expected a RouteSpec with a valid Service name")
            if (
                not route.capabilities
                or not _valid_capabilities(route.capabilities)
                or not _valid_capabilities(route.side_effect_capabilities)
                or not set(route.side_effect_capabilities).issubset(route.capabilities)
            ):
                raise ValueError("Invalid Route capability lists")

            if isinstance(route.hostname, str) and route.path is None:
                host = _normalize_hostname(route.hostname)
                if host in hosts:
                    raise ValueError("Duplicate Route hostname")
                hosts[host] = route
            elif isinstance(route.path, str) and route.hostname is None:
                path = _path_key(route.path)
                if path in paths:
                    raise ValueError("Duplicate Route path")
                paths[path] = route
            else:
                raise ValueError("A Route requires exactly one hostname or path")

        self._hosts = MappingProxyType(hosts)
        self._paths = MappingProxyType(paths)
        self.requires_token = any(
            route.side_effect_capabilities
            for route in (*hosts.values(), *paths.values())
        )

    def match(self, host: str, raw_path: bytes) -> RouteSpec | None:
        if raw_path == b"/" and host in self._hosts:
            return self._hosts[host]
        return self._paths.get(raw_path)
