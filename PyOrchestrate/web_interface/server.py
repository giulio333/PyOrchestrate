"""
HTTP Server for PyOrchestrate Web Interface

Provides a REST API for orchestrator monitoring and optional workload control.
Communicates with the orchestrator via ZeroMQ using the same
protocol as the CLI. Blocking command requests run in FastAPI worker threads
so the event loop remains available for health checks and other requests.
"""

import argparse
from hmac import compare_digest
import json
import logging
import os
from typing import Annotated, Dict, Any, Optional, List
from fastapi import FastAPI, HTTPException, Depends, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
import uvicorn

from PyOrchestrate import __version__
from PyOrchestrate.client import OrchestratorUnavailable, request
from PyOrchestrate.cli import CLIConstants
from PyOrchestrate.core.utilities.messaging import is_local_only
from PyOrchestrate.web_interface.console_api import add_console_routes
from PyOrchestrate.web_interface.hosts import check_name, refuse_other_hosts
from PyOrchestrate.web_interface.manifest_api import add_manifest_routes
from PyOrchestrate.web_interface.pages import add_page_routes


class WebServerConfig(BaseModel):
    """Configuration for the web server.

    It answers a request made to an address, to ``localhost``, to the name in ``host``
    or to one of ``allowed_hosts``, and refuses any other name.
    """

    host: str = "127.0.0.1"
    port: int = 8000
    socket_path: str = CLIConstants.DEFAULT_ZMQ_ADDRESS
    enable_auth: bool = False
    allow_control: bool = False
    auth_token: Optional[str] = None
    cors_origins: List[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    allowed_hosts: List[Annotated[str, AfterValidator(check_name)]] = []


_OPEN_TO_OTHERS = (
    "Warning: other machines can reach this address and no token is asked. Whoever "
    "does can read the orchestrator, and what the agents write if it allows logs{more}. "
    "Add --enable-auth to ask for one."
)
_NOT_JSON = (
    "A POST from a browser needs Content-Type: application/json, which another "
    "site cannot send without permission."
)


async def _refuse_other_sites(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Refuse the POSTs a browser sends to another site without asking it first.

    A request with an ``Origin`` comes from a browser, which may send JSON across
    sites only after a preflight, and CORS refuses that to origins that are not
    allowed. Every POST of this server is under ``/api``; the path is not looked
    at, as it changes when the application is mounted.
    """
    if request.method == "POST" and "origin" in request.headers:
        media_type = request.headers.get("content-type", "").partition(";")[0]
        if media_type.strip().lower() != "application/json":
            return JSONResponse({"detail": _NOT_JSON}, status_code=415)
    return await call_next(request)


def _worth_logging(record: logging.LogRecord) -> bool:
    """Leave out of the access log the readings of the API that succeed.

    One open console makes some 130 000 of them a day. ``record.args`` is what
    uvicorn gives: client, method, path with its query, HTTP version and status.
    """
    if not isinstance(record.args, tuple) or len(record.args) != 5:
        return True
    _, method, path, _, status = record.args
    reading = method == "GET" and str(path).startswith("/api/")
    return not (reading and isinstance(status, int) and status < 400)


# A cancel or a run reads no body. Declaring one makes "Try it out" on /docs send the JSON
# type a browser needs, and leaves a POST without a body as it was.
_EMPTY_BODY = {
    "requestBody": {
        "required": False,
        "content": {"application/json": {"schema": {"type": "object"}}},
    }
}


class ScaleRequest(BaseModel):
    replicas: Any = Field(description="Nonnegative integer replica target.")


class OrchestratorClient:
    """Client for communicating with the orchestrator via ZeroMQ."""

    def __init__(self, socket_path: str):
        self.zmq_address = socket_path

    def send_command(
        self,
        command: str,
        args: Optional[List[Any]] = None,
        *,
        timeout: float = 5.0,
    ) -> Dict[str, Any]:
        """Send a command to the orchestrator and return the response.

        The command may still have failed on the orchestrator: this returns the
        response payload as it is, error responses included. The request owns
        its channel and closes it before returning, in the same thread.

        Args:
            command: Runtime command name, as accepted by the CLI.
            args: Optional command arguments.
            timeout: Seconds to wait for the answer.

        Returns:
            Dict[str, Any]: The response payload sent by the orchestrator.

        Raises:
            HTTPException: ``503`` when the orchestrator does not answer within
                the timeout, ``500`` when the request could not be sent at all.
        """
        try:
            return request(
                self.zmq_address,
                command,
                args,
                sender="web_interface",
                timeout=timeout,
            )
        except OrchestratorUnavailable as e:
            if e.timed_out:
                raise HTTPException(
                    status_code=503,
                    detail=f"Cannot connect to orchestrator at {self.zmq_address}",
                )
            raise HTTPException(
                status_code=500,
                detail=f"Communication error: {e.__cause__ or e}",
            )


class PyOrchestrateWebServer:
    """Main web server class."""

    def __init__(self, config: WebServerConfig):
        self.config = config
        self.app = FastAPI(
            title="PyOrchestrate Web Interface",
            description=(
                "Monitor a PyOrchestrate orchestrator and, with --allow-control, "
                "change its workloads and configuration"
            ),
            version=__version__,
        )
        self.orchestrator_client = OrchestratorClient(config.socket_path)
        self._setup_middleware()
        self._setup_routes()

    def _setup_middleware(self):
        """Setup CORS and other middleware."""
        # Added first, so it is inside CORS: a preflight never reaches it, and an
        # allowed origin can read why it was refused.
        self.app.add_middleware(BaseHTTPMiddleware, dispatch=_refuse_other_sites)
        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=self.config.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST"] if self.config.allow_control else ["GET"],
            allow_headers=["*"],
        )
        # Added last, so it comes before everything else, CORS included.
        own = self.config.host.lower().removesuffix(".")
        names = ("localhost", own, *self.config.allowed_hosts)
        self.app.add_middleware(BaseHTTPMiddleware, dispatch=refuse_other_hosts(names))

    def _setup_auth(self):
        """Setup authentication if enabled."""
        if not self.config.enable_auth:
            return None

        security = HTTPBearer()
        token = (self.config.auth_token or "").encode()

        def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
            # Without a token of its own, the server lets nobody in.
            if not token or not compare_digest(credentials.credentials.encode(), token):
                raise HTTPException(
                    status_code=401, detail="Invalid authentication token"
                )
            return credentials.credentials

        return verify_token

    def _setup_routes(self):
        """Setup API routes."""
        auth_dependency = self._setup_auth()
        protected = [Depends(auth_dependency)] if auth_dependency is not None else []
        add_page_routes(self.app)
        add_manifest_routes(
            self.app,
            self.orchestrator_client,
            allow_control=self.config.allow_control,
            auth=auth_dependency,
        )
        add_console_routes(
            self.app,
            self.orchestrator_client,
            allow_control=self.config.allow_control,
            socket=self.config.socket_path,
            auth=auth_dependency,
        )

        @self.app.get("/api/health", dependencies=protected)
        async def health_check():
            """Health check endpoint."""
            return {"status": "healthy", "service": "pyorchestrate-web"}

        @self.app.get("/api/orchestrator/status", dependencies=protected)
        def get_orchestrator_status():
            """Get orchestrator status."""
            return JSONResponse(self.orchestrator_client.send_command("status"))

        @self.app.get("/api/agents", dependencies=protected)
        def list_agents():
            """List all agents and their status."""
            return JSONResponse(self.orchestrator_client.send_command("ps"))

        @self.app.get("/api/agents/{agent_name}", dependencies=protected)
        def get_agent_status(agent_name: str):
            """Get status of a specific agent."""
            return JSONResponse(
                self.orchestrator_client.send_command("status", [agent_name])
            )

        def workload_response(command: str, args: list, *, write: bool = False):
            if write and not self.config.allow_control:
                raise HTTPException(
                    status_code=403, detail="Workload control is disabled"
                )
            response = self.orchestrator_client.send_command(command, args)
            http_status = (
                200
                if response.get("status") == "success"
                else response.get("code", 500)
            )
            return JSONResponse(response, status_code=http_status)

        # A name may hold slashes, so it takes the rest of the path. The second
        # address is here or `{name:path}` would take it as an empty name.
        @self.app.get("/api/workloads", dependencies=protected)
        @self.app.get(
            "/api/workloads/", dependencies=protected, include_in_schema=False
        )
        def list_workloads():
            return workload_response("list_workloads", [])

        @self.app.get("/api/workloads/{name:path}", dependencies=protected)
        def workload_status(name: str):
            return workload_response("workload_status", [name])

        @self.app.post("/api/workloads/{name:path}/scale", dependencies=protected)
        def scale_workload(name: str, body: ScaleRequest):
            return workload_response(
                "scale_workload", [name, body.replicas], write=True
            )

        @self.app.post(
            "/api/workloads/{name:path}/cancel",
            dependencies=protected,
            openapi_extra=_EMPTY_BODY,
        )
        def cancel_job(name: str):
            return workload_response("cancel_job", [name], write=True)

        @self.app.post(
            "/api/workloads/{name:path}/run",
            dependencies=protected,
            openapi_extra=_EMPTY_BODY,
        )
        def run_job(name: str):
            return workload_response("run_job", [name], write=True)

        @self.app.get("/api/orchestrator/stats", dependencies=protected)
        def get_stats():
            """Get real-time orchestrator and agent statistics."""
            return JSONResponse(self.orchestrator_client.send_command("stats"))

        @self.app.get("/api/history", dependencies=protected)
        def get_event_history(
            last: Optional[int] = None,
            agent: Optional[str] = None,
            event_type: Optional[str] = None,
            after_seq: Optional[int] = None,
            calls: Optional[bool] = None,
        ):
            """Get event history with optional filtering."""
            params: Dict[str, Any] = {}
            if last is not None:
                params["last"] = last
            if agent is not None:
                params["agent"] = agent
            if event_type is not None:
                params["event_name"] = event_type
            if after_seq is not None:
                params["after_seq"] = after_seq
            if calls is not None:
                params["calls"] = calls

            args = [json.dumps(params)] if params else []
            return JSONResponse(self.orchestrator_client.send_command("history", args))

        @self.app.get("/api/history/stats", dependencies=protected)
        def get_history_stats(agent: Optional[str] = None):
            """Get aggregated event statistics."""
            params = {}
            if agent is not None:
                params["agent"] = agent

            args = [json.dumps(params)] if params else []
            return JSONResponse(
                self.orchestrator_client.send_command("history-stats", args)
            )

    def run(self):
        """Run the web server."""
        logging.getLogger("uvicorn.access").addFilter(_worth_logging)
        uvicorn.run(
            self.app, host=self.config.host, port=self.config.port, log_level="info"
        )


def _is_open_to_others(config: WebServerConfig) -> bool:
    """Tell whether another machine can read the API without a token."""
    host = f"[{config.host}]" if ":" in config.host else config.host
    return not config.enable_auth and not is_local_only(f"tcp://{host}:{config.port}")


def create_app(config: WebServerConfig) -> FastAPI:
    """Factory function to create the FastAPI app."""
    server = PyOrchestrateWebServer(config)
    return server.app


def _host_option(value: str) -> str:
    try:
        return check_name(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PyOrchestrate Web Interface")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind to")
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        type=_host_option,
        metavar="NAME",
        help="Another name of this server, such as the one of a proxy before it. "
        "Repeat it for more. Addresses and localhost need none",
    )
    parser.add_argument(
        "--allow-control", action="store_true", help="Allow workload mutations"
    )
    parser.add_argument("--port", type=int, default=8000, help="Port to bind to")
    parser.add_argument(
        "--socket",
        default=CLIConstants.DEFAULT_ZMQ_ADDRESS,
        help="ZeroMQ address of orchestrator",
    )
    parser.add_argument(
        "--enable-auth", action="store_true", help="Enable token-based authentication"
    )
    token = parser.add_mutually_exclusive_group()
    token.add_argument(
        "--auth-token-env",
        metavar="VARIABLE",
        help="Environment variable that holds the token for --enable-auth",
    )
    token.add_argument(
        "--auth-token",
        help="The token itself, which other users of this machine can read in the "
        "list of processes",
    )
    return parser


def _read_arguments() -> WebServerConfig:
    parser = _parser()
    args = parser.parse_args()
    token = args.auth_token
    if args.auth_token_env is not None:
        token = os.environ.get(args.auth_token_env)
        if not token:
            parser.error(f"the variable {args.auth_token_env} holds no token")
    if args.enable_auth and not token:
        parser.error("--enable-auth needs --auth-token-env or --auth-token")
    return WebServerConfig(
        allow_control=args.allow_control,
        host=args.host,
        port=args.port,
        socket_path=args.socket,
        enable_auth=args.enable_auth,
        auth_token=token,
        allowed_hosts=args.allowed_host,
    )


def main():
    """Entry point for the web server."""
    config = _read_arguments()
    server = PyOrchestrateWebServer(config)

    print(f"Starting PyOrchestrate Web Interface on {config.host}:{config.port}")
    print(f"Connecting to orchestrator at: {config.socket_path}")
    if config.enable_auth:
        print("Authentication: ENABLED")
    if _is_open_to_others(config):
        more = ", and change its workloads and configuration"
        print(_OPEN_TO_OTHERS.format(more=more if config.allow_control else ""))

    try:
        server.run()
    except KeyboardInterrupt:
        print("\nShutting down web server...")


if __name__ == "__main__":
    main()
