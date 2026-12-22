"""Lifecycle of the HTTP listener owned by an orchestrator."""

from os import environ
import socket
from threading import Event, Thread
from time import monotonic
from typing import TYPE_CHECKING

import uvicorn

from PyOrchestrate.web_interface.gateway import create_gateway_app, replace_routes
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec

if TYPE_CHECKING:
    from PyOrchestrate import Orchestrator


class GatewayServer:
    def __init__(self, orchestrator: "Orchestrator", config: GatewayConfig) -> None:
        token = None
        if config.auth_token_env is not None:
            token = environ.get(config.auth_token_env)
            if token is None:
                raise ValueError("The configured gateway token variable is missing")
        self._app = create_gateway_app(
            orchestrator, config.routes, auth_token=token, timeout=config.timeout
        )
        self._server = uvicorn.Server(
            uvicorn.Config(
                self._app,
                host=config.host,
                port=config.port,
                lifespan="off",
                ws="none",
                proxy_headers=False,
                log_config=None,
                timeout_graceful_shutdown=2,
            )
        )
        self._thread: Thread | None = None
        self._bound: tuple[str, int] | None = None
        self._exited = Event()
        self._failure: BaseException | None = None
        self._logger = orchestrator.logger

    @property
    def address(self) -> tuple[str, int] | None:
        if self._server.started and not self._exited.is_set():
            return self._bound
        return None

    def replace_routes(self, routes: tuple[RouteSpec, ...]) -> None:
        replace_routes(self._app, routes)

    def start(self) -> None:
        config = self._server.config
        family = socket.AF_INET6 if ":" in config.host else socket.AF_INET
        listener = socket.create_server(
            (config.host, config.port), family=family, backlog=config.backlog
        )
        try:
            host, port, *_ = listener.getsockname()
            self._bound = (host, port)
            self._thread = Thread(
                target=self._run, args=(listener,), name="HTTPGateway", daemon=True
            )
            self._thread.start()
        except BaseException:
            listener.close()
            raise

        try:
            deadline = monotonic() + 5.0
            while self.address is None:
                if self._exited.wait(0.01):
                    raise RuntimeError(
                        "HTTP gateway failed to start"
                    ) from self._failure
                if monotonic() >= deadline:
                    raise TimeoutError("HTTP gateway did not become ready")
        except BaseException:
            self.request_stop()
            self.join()
            listener.close()
            raise

    def _run(self, listener: socket.socket) -> None:
        try:
            with listener:
                self._server.run(sockets=[listener])
        except (Exception, SystemExit) as error:
            self._failure = error
            if self._server.started:
                self._logger.error(f"HTTP gateway stopped unexpectedly: {error}")
        finally:
            self._exited.set()

    def request_stop(self) -> None:
        self._server.should_exit = True

    def join(self) -> bool:
        if self._thread is None:
            return True
        self._thread.join(timeout=5.0)
        return not self._thread.is_alive()
