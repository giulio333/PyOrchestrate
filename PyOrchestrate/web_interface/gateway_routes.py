"""Exact hostname and path mappings for the HTTP gateway."""

from collections.abc import Iterable
from dataclasses import dataclass
import re
from types import MappingProxyType

from PyOrchestrate.core.capabilities.service import valid_name

_HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOSTNAME = re.compile(rf"{_HOST_LABEL}(?:\.{_HOST_LABEL})*", re.ASCII | re.IGNORECASE)
_PATH_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")


@dataclass(frozen=True, kw_only=True)
class RouteSpec:
    """Expose named Service capabilities at one exact HTTP address."""

    service: str
    capabilities: tuple[str, ...]
    hostname: str | None = None
    path: str | None = None
    side_effect_capabilities: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class GatewayConfig:
    """Enable an orchestrator-owned HTTP listener for the configured Routes."""

    routes: tuple[RouteSpec, ...]
    host: str = "127.0.0.1"
    port: int = 8001
    timeout: float = 5.0
    auth_token_env: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.routes, tuple):
            raise ValueError("Gateway routes must be a tuple of RouteSpec values")
        if not valid_name(self.host):
            raise ValueError("Invalid gateway bind host")
        if type(self.port) is not int or not 0 <= self.port <= 65535:
            raise ValueError("Invalid gateway bind port")
        if self.auth_token_env is not None and not valid_name(self.auth_token_env):
            raise ValueError("Invalid gateway token environment variable name")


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
