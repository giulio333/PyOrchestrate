"""Serve explicitly exposed Service capabilities over HTTP."""

import asyncio
from collections.abc import Iterable, Mapping
from hmac import compare_digest
import json
from math import isfinite
from time import time
from typing import Any

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse

from PyOrchestrate import Orchestrator
from PyOrchestrate.core.capabilities import CapabilityError, ServiceError
from PyOrchestrate.core.capabilities.service import valid_name, valid_timeout
from PyOrchestrate.web_interface.gateway_routes import (
    RouteSpec,
    RouteTable,
    normalize_request_host,
)

__all__ = ["RouteSpec", "create_gateway_app"]

_BODY_LIMIT = 64 * 1024
_JSON_DEPTH_LIMIT = 64
_USAGE = (
    "Send a POST with Content-Type: application/json and a body like "
    '{"capability": "<name>", "arguments": {}}'
)
_ERROR_NAMES = {
    400: "invalid_request",
    401: "unauthorized",
    403: "forbidden",
    404: "target_not_found",
    405: "method_not_allowed",
    409: "no_ready_replica",
    413: "body_too_large",
    415: "unsupported_media_type",
    429: "replicas_busy",
    500: "invocation_failed",
    502: "replica_lost",
    503: "service_unavailable",
    504: "deadline_exceeded",
}


def _error(
    status: int, *, name: str | None = None, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": name or _ERROR_NAMES[status]}},
        status_code=status,
        headers=headers,
    )


def _matches_bearer(request: Request, token: bytes) -> bool:
    values = request.headers.getlist("authorization")
    if len(values) != 1:
        return False
    scheme, _, credentials = values[0].partition(" ")
    return scheme.lower() == "bearer" and compare_digest(
        credentials.encode("latin-1"), token
    )


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return value


def _finite_float(value: str) -> float:
    number = float(value)
    if not isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def _check_json_content_type(request: Request) -> None:
    values = request.headers.getlist("content-type")
    if len(values) != 1:
        raise HTTPException(415)
    media, *parameters = values[0].split(";")
    if media.strip().lower() != "application/json":
        raise HTTPException(415)
    for parameter in parameters:
        name, _, value = parameter.partition("=")
        if (
            name.strip().lower() == "charset"
            and value.strip().strip('"').lower() != "utf-8"
        ):
            raise HTTPException(415)


def _check_json_depth(value: dict[str, Any]) -> None:
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if not isinstance(item, (dict, list)):
            continue
        if depth > _JSON_DEPTH_LIMIT:
            raise HTTPException(400)
        children = item.values() if isinstance(item, dict) else item
        stack.extend((child, depth + 1) for child in children)


def _expected_error(error: ServiceError) -> JSONResponse:
    """Tell it whole: unlike any other failure, it is meant for the caller."""
    told = {
        "code": "capability_error",
        "reason": error.reason,
        "message": str(error),
        "data": error.data,
    }
    try:
        return JSONResponse({"error": told}, status_code=422)
    except ValueError:  # Text that UTF-8 has not.
        return _error(500)


async def _read_invocation(request: Request) -> tuple[str, dict[str, Any]]:
    _check_json_content_type(request)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _BODY_LIMIT:
            raise HTTPException(413)
        body.extend(chunk)
    try:
        payload = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=_json_object,
            parse_float=_finite_float,
            parse_constant=_finite_float,
        )
    except (ValueError, RecursionError) as error:
        raise HTTPException(400) from error
    if not (
        isinstance(payload, dict)
        and payload.keys() == {"capability", "arguments"}
        and valid_name(payload["capability"])
        and isinstance(payload["arguments"], dict)
    ):
        raise HTTPException(400)
    _check_json_depth(payload)
    return payload["capability"], payload["arguments"]


def _request_route(request: Request, table: RouteTable) -> RouteSpec | None:
    hosts = request.headers.getlist("host")
    if len(hosts) != 1:
        raise HTTPException(400)
    try:
        host = normalize_request_host(hosts[0])
    except ValueError as error:
        raise HTTPException(400) from error
    raw_path = request.scope.get("raw_path")
    if raw_path is None:
        # Without the original bytes, an encoded alias cannot be distinguished.
        return None
    return table.match(host, raw_path)


async def _describe(orchestrator: Orchestrator, route: RouteSpec) -> JSONResponse:
    """Tell what the Route offers, without running anything."""
    # A Route with grants always requires the token, so its caller has them.
    specs = await run_in_threadpool(
        orchestrator.capability_broker.describe_service,
        route.service,
        route.capabilities,
        route.side_effect_capabilities,
    )
    capabilities = [spec.to_dict() for spec in specs]
    for entry in capabilities:
        # The timeout of the gateway is usually shorter: this one would mislead.
        del entry["timeout"]
    return JSONResponse(
        {"usage": _USAGE, "capabilities": capabilities},
        headers={"Cache-Control": "no-store"},
    )


async def _invoke(
    orchestrator: Orchestrator,
    route: RouteSpec,
    request: Request,
    *,
    authenticated: bool,
    deadline: float,
) -> JSONResponse:
    capability, args = await _read_invocation(request)
    if capability not in route.capabilities:
        return _error(404)
    result = await run_in_threadpool(
        orchestrator.capability_broker.invoke_service,
        route.service,
        capability,
        args,
        allow_side_effects=authenticated
        and capability in route.side_effect_capabilities,
        deadline=deadline,
        route=route.hostname or route.path,
    )
    try:
        return JSONResponse({"result": result})
    except (TypeError, ValueError, RecursionError):
        return _error(500)


def replace_routes(app: FastAPI, routes: Iterable[RouteSpec]) -> None:
    """Swap the Routes of a gateway app; a rejected set leaves the old ones."""
    table = RouteTable(routes)
    if table.requires_token and not app.state.has_token:
        raise ValueError("A Route with side-effect grants requires a bearer token")
    app.state.routes = table


def create_gateway_app(
    orchestrator: Orchestrator,
    routes: Iterable[RouteSpec],
    *,
    auth_token: str | None = None,
    timeout: float = 5.0,
) -> FastAPI:
    """Build a gateway for a caller-owned orchestrator in this process.

    On the address of a Route, a ``POST`` calls a capability and a ``GET`` lists
    those that can be called, with their arguments, without running anything.
    """
    if not valid_timeout(timeout):
        raise ValueError("Invalid gateway timeout")
    if auth_token is not None and (
        not isinstance(auth_token, str)
        or not auth_token
        or not auth_token.isascii()
        or not auth_token.isprintable()
        or any(char.isspace() for char in auth_token)
    ):
        raise ValueError("Invalid gateway bearer token")
    token = auth_token.encode("ascii") if auth_token is not None else None
    app = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
    )
    app.state.has_token = token is not None
    replace_routes(app, routes)

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        return _error(error.status_code, headers=error.headers)

    # One route for both methods: with two, the `Allow` of a 405 would name only
    # the method of the first.
    @app.api_route("/{route_path:path}", methods=["GET", "POST"])
    async def serve(request: Request) -> JSONResponse:
        deadline = time() + timeout
        route = _request_route(request, app.state.routes)
        if route is None:
            return _error(404, name="route_not_found")
        authenticated = token is not None and _matches_bearer(request, token)
        if token is not None and not authenticated:
            return _error(401, headers={"WWW-Authenticate": "Bearer"})
        try:
            async with asyncio.timeout(max(0, deadline - time())):
                if request.method == "GET":
                    return await _describe(orchestrator, route)
                return await _invoke(
                    orchestrator,
                    route,
                    request,
                    authenticated=authenticated,
                    deadline=deadline,
                )
        except ServiceError as error:
            return _expected_error(error)
        except CapabilityError as error:
            status = error.code if error.code in _ERROR_NAMES else 500
            return _error(status)
        except TimeoutError:
            return _error(504)
        except ClientDisconnect:
            return _error(400)

    return app
