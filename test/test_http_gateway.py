"""Exercise the gateway over loopback HTTP with real workload replicas."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection
import json
import math
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Event, Thread

import pytest
import uvicorn

from PyOrchestrate import AgentTemplate, DeploymentSpec, ServiceSpec
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.capabilities import ServiceError, capability
from PyOrchestrate.core.orchestrator.event_store import CAPABILITY_INVOKED
from PyOrchestrate.web_interface.gateway import RouteSpec, create_gateway_app
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for

TOKEN = "test-gateway-secret"


@pytest.fixture
def engine():
    with running_engine() as orchestrator:
        yield orchestrator


@contextmanager
def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            wait_for(lambda: server.started)
            yield port
        finally:
            server.should_exit = True
            thread.join(8)
            assert not thread.is_alive()


def send(port, path, body=b"", *, method="POST", host="localhost", headers=()):
    connection = HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        connection.putrequest(method, path, skip_host=True)
        connection.putheader("Host", host)
        connection.putheader("Content-Length", str(len(body)))
        for key, value in headers:
            connection.putheader(key, value)
        connection.endheaders(body)
        response = connection.getresponse()
        return response.status, json.loads(response.read()), response.headers
    finally:
        connection.close()


def invoke(port, path="/reports", name="identity", args=None, *, token=None, **options):
    headers = [("Content-Type", "application/json")]
    if token is not None:
        headers.append(("Authorization", f"Bearer {token}"))
    body = json.dumps({"capability": name, "arguments": args or {}}).encode()
    return send(port, path, body, headers=headers, **options)


def describe(port, path="/reports", body=b"", *, token=None, **options):
    headers = [] if token is None else [("Authorization", f"Bearer {token}")]
    return send(port, path, body, method="GET", headers=headers, **options)


def described_names(response):
    assert response[0] == 200
    return [entry["name"] for entry in response[1]["capabilities"]]


def error_response(response, status, code):
    assert response[:2] == (status, {"error": {"code": code}})


def deploy(engine, name, agent, config=None):
    engine.apply(DeploymentSpec(name, AgentTemplate(agent, config), 1))
    wait_for(lambda: engine.capability_broker.is_ready(name))


def path_route(*names, path="/reports", effects=()):
    return RouteSpec(
        service="reports",
        path=path,
        capabilities=names,
        side_effect_capabilities=effects,
    )


class TooLong(ServiceError):
    """The title is too long."""

    reason = "too_long"


class Worker(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Identify the attempt")
    def identity(self) -> str:
        return str(self._attempt_key)

    @capability(description="Raise an application exception")
    def broken(self) -> str:
        raise RuntimeError("private-detail")

    @capability(description="Raise an expected error")
    def refuse(self, data: bool = True) -> str:
        raise TooLong("80 at most", data={"most": 80} if data else None)


@pytest.mark.parametrize(
    "routes, options",
    [
        ([RouteSpec(service="reports", capabilities=("identity",))], {}),
        (
            [
                RouteSpec(
                    service="reports",
                    capabilities=("identity",),
                    path="/a",
                    hostname="a",
                )
            ],
            {},
        ),
        (
            [
                RouteSpec(
                    service="reports", capabilities=("identity",), hostname="example:80"
                )
            ],
            {},
        ),
        ([path_route("identity", path="/a/../b")], {}),
        ([path_route("identity", path="/a/")], {}),
        ([path_route()], {}),
        ([path_route("identity", "identity")], {}),
        ([path_route("identity", effects=("different",))], {"auth_token": TOKEN}),
        ([path_route("identity", effects=("identity",))], {}),
        ([path_route("identity")], {"timeout": float("inf")}),
        ([path_route("identity")], {"auth_token": "whitespace bad"}),
        ([path_route("identity")], {"auth_token": ""}),
        (
            [
                RouteSpec(
                    service="reports",
                    capabilities=("identity",),
                    hostname="Reports.Example.",
                ),
                RouteSpec(
                    service="reports",
                    capabilities=("identity",),
                    hostname="reports.example",
                ),
            ],
            {},
        ),
    ],
)
def test_route_registration_rejects_invalid_config(engine, routes, options):
    with pytest.raises(ValueError):
        create_gateway_app(engine, routes, **options)


def test_route_registration_and_matching(engine):
    engine.apply_service(ServiceSpec("reports", "path-worker"))
    engine.apply_service(ServiceSpec("host-service", "host-worker"))
    deploy(engine, "path-worker", Worker)
    deploy(engine, "host-worker", Worker)
    host_route = RouteSpec(
        service="host-service", hostname="Reports.Example.", capabilities=("identity",)
    )
    routes = [path_route("identity", path="/"), path_route("identity"), host_route]
    with serve(create_gateway_app(engine, routes)) as port:
        status, host, _ = invoke(port, "/", host="REPORTS.example:1234")
        assert status == 200
        status, path, _ = invoke(port, "/", host="other.example")
        assert status == 200 and path != host
        assert invoke(port, "/reports?x=1")[:2] == (200, path)
        for missing in ("/unknown", "/reports/", "/%72eports", "/REPORTS"):
            error_response(invoke(port, missing), 404, "route_not_found")
        for value in ("invalid..example", "example:99999"):
            error_response(invoke(port, host=value), 400, "invalid_request")
        error_response(
            send(port, "/reports", headers=[("Host", "other")]), 400, "invalid_request"
        )
        response = send(port, "/reports", method="PUT")
        error_response(response, 405, "method_not_allowed")
        # Starlette joins a set: the order changes from one process to another.
        assert set(response[2]["Allow"].split(", ")) == {"GET", "POST"}

    with serve(create_gateway_app(engine, [host_route])) as port:
        error_response(
            send(port, "/", headers=[("X-Forwarded-Host", "reports.example")]),
            404,
            "route_not_found",
        )


@dataclass
class Report:
    title: str


def test_gateway_validate_arguments_and_hide_internal_capabilities(engine):
    executions = []

    class Reports(Worker):
        @capability(description="Summarize a report")
        def summarize(self, title: str) -> str:
            executions.append(title)
            return f"{title} summarized"

        @capability(description="Preview a report")
        def preview(self, report: Report) -> str:
            executions.append(report.title)
            return report.title

    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Reports)
    with serve(
        create_gateway_app(engine, [path_route("summarize", "preview", "missing")])
    ) as port:
        assert invoke(port, name="summarize", args={"title": "Weekly report"})[:2] == (
            200,
            {"result": "Weekly report summarized"},
        )
        for name, args in (
            ("summarize", {"title": 42}),
            ("summarize", {}),
            ("preview", {"report": {"title": "Weekly report", "extra": True}}),
        ):
            error_response(invoke(port, name=name, args=args), 400, "invalid_request")
        json_header = [("Content-Type", "application/json")]
        for arguments in (
            b'{ "title": "\xff" }',
            b'{ "title": "a", "title": "b" }',
            b'{ "title": 1e309 }',
            b'{ "title": NaN }',
            b'{},"allow_side_effects":true',
            b"[]",
        ):
            body = b'{"capability":"summarize","arguments":' + arguments + b"}"
            error_response(
                send(port, "/reports", body, headers=json_header),
                400,
                "invalid_request",
            )
        error_response(
            send(port, "/reports", b" " * 65537, headers=json_header),
            413,
            "body_too_large",
        )
        error_response(send(port, "/reports", b"{}"), 415, "unsupported_media_type")
        for name in ("identity", "missing"):
            error_response(invoke(port, name=name), 404, "target_not_found")
    assert executions == ["Weekly report"]


class Publisher(Worker):
    executions: list[str]

    @capability(description="Summarize a report", errors=[TooLong])
    def summarize(self, title: str) -> str:
        self.executions.append(title)
        return f"{title} summarized"

    @capability(description="Publish a report", side_effects=True)
    def publish(self) -> None:
        self.executions.append("published")


def test_get_describes_the_route(engine):
    routes = [
        path_route("summarize", "missing", "publish"),
        RouteSpec(
            service="reports", hostname="reports.example", capabilities=("identity",)
        ),
    ]
    with serve(create_gateway_app(engine, routes)) as port:
        error_response(describe(port, "/unknown"), 404, "route_not_found")
        error_response(describe(port), 404, "target_not_found")
        engine.apply_service(ServiceSpec("reports", "worker"))
        error_response(describe(port), 409, "no_ready_replica")
        deploy(engine, "worker", Publisher)
        status, body, headers = describe(port)
        assert status == 200
        assert headers["Cache-Control"] == "no-store"
        assert body == {
            "usage": "Send a POST with Content-Type: application/json and a body like "
            '{"capability": "<name>", "arguments": {}}',
            "capabilities": [
                {
                    "name": "summarize",
                    "description": "Summarize a report",
                    "side_effects": False,
                    "input_schema": {
                        "type": "object",
                        "properties": {"title": {"type": "string"}},
                        "required": ["title"],
                        "additionalProperties": False,
                    },
                    "output_schema": {"type": "string"},
                    "errors": [
                        {
                            "reason": "too_long",
                            "description": "The title is too long.",
                        }
                    ],
                }
            ],
        }
        by_host = describe(port, "/", host="reports.example")
        assert described_names(by_host) == ["identity"]


def test_get_never_runs_a_capability(engine):
    class Recorder(Publisher):
        executions = []

    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Recorder)
    body = b'{"capability":"summarize","arguments":{"title":"Weekly report"}}'
    query = "/reports?capability=summarize&arguments=%7B%22title%22:%22a%22%7D"
    with serve(create_gateway_app(engine, [path_route("summarize")])) as port:
        assert described_names(describe(port, query)) == ["summarize"]
        assert described_names(describe(port, body=body)) == ["summarize"]
        traffic = engine.capability_broker.traffic()
        assert (traffic.calls, traffic.refusals) == ({}, {})
        assert Recorder.executions == []
        # The same body does run with a POST.
        json_header = [("Content-Type", "application/json")]
        assert send(port, "/reports", body, headers=json_header)[0] == 200
        assert Recorder.executions == ["Weekly report"]


def test_get_answers_while_every_replica_is_busy(engine):
    entered, release = Event(), Event()

    class Held(Worker):
        @capability(description="Hold a report")
        def hold(self) -> None:
            entered.set()
            assert release.wait(8)

    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Held)
    with serve(create_gateway_app(engine, [path_route("hold")], timeout=8)) as port:
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                held = pool.submit(invoke, port, name="hold")
                assert entered.wait(5)
                error_response(invoke(port, name="hold"), 429, "replicas_busy")
                assert described_names(describe(port)) == ["hold"]
            finally:
                release.set()
            assert held.result(5)[0] == 200


def test_get_requires_the_token(engine):
    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Publisher)
    routes = [
        path_route("summarize", "publish", effects=("publish",)),
        path_route("summarize", "publish", path="/readonly"),
    ]
    with serve(create_gateway_app(engine, routes, auth_token=TOKEN)) as port:
        for token in (None, "invalid"):
            response = describe(port, token=token)
            error_response(response, 401, "unauthorized")
            assert response[2]["WWW-Authenticate"] == "Bearer"
        granted = describe(port, token=TOKEN)
        assert described_names(granted) == ["summarize", "publish"]
        readonly = describe(port, "/readonly", token=TOKEN)
        assert described_names(readonly) == ["summarize"]


def test_gateway_limits_json_container_depth_before_dispatch(engine):
    executions = []

    class Reports(Worker):
        @capability(description="Count report sections")
        def count(self, sections: list) -> int:
            executions.append(self.name)
            return len(sections)

    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Reports)
    nested = [0]
    for _ in range(61):
        nested = [nested]
    with serve(create_gateway_app(engine, [path_route("count")])) as port:
        assert invoke(port, name="count", args={"sections": nested})[:2] == (
            200,
            {"result": 1},
        )
        error_response(
            invoke(port, name="count", args={"sections": [nested]}),
            400,
            "invalid_request",
        )
    assert executions == ["worker"]


def test_gateway_side_effects_require_route_grant_and_bearer(engine):
    executions = []

    class Read(Worker):
        @capability(description="Read a report")
        def report(self) -> str:
            return "read"

    class Write(Worker):
        @capability(description="Publish a report", side_effects=True)
        def report(self) -> str:
            executions.append("write")
            return "published"

    engine.apply_service(ServiceSpec("reports", "read"))
    deploy(engine, "read", Read)
    deploy(engine, "write", Write)
    routes = [
        path_route("report"),
        path_route("report", path="/", effects=("report",)),
        RouteSpec(
            service="reports", hostname="readonly.example", capabilities=("report",)
        ),
    ]
    with serve(create_gateway_app(engine, routes, auth_token=TOKEN)) as port:
        for token in (None, "invalid"):
            response = invoke(port, name="report", token=token)
            error_response(response, 401, "unauthorized")
            assert response[2]["WWW-Authenticate"] == "Bearer"
        duplicate = [("Authorization", f"Bearer {TOKEN}")] * 2
        error_response(send(port, "/reports", headers=duplicate), 401, "unauthorized")
        assert invoke(port, name="report", token=TOKEN)[:2] == (200, {"result": "read"})
        engine.apply_service(ServiceSpec("reports", "write"))
        error_response(invoke(port, name="report", token=TOKEN), 403, "forbidden")
        error_response(
            invoke(port, "/", name="report", token=TOKEN, host="readonly.example"),
            403,
            "forbidden",
        )
        forged = b'{"capability":"report","arguments":{},"allow_side_effects":true}'
        error_response(
            send(
                port,
                "/reports",
                forged,
                headers=[
                    ("Content-Type", "application/json"),
                    ("Authorization", f"Bearer {TOKEN}"),
                ],
            ),
            400,
            "invalid_request",
        )
        assert executions == []
        assert invoke(port, "/", name="report", token=TOKEN)[:2] == (
            200,
            {"result": "published"},
        )
    with serve(create_gateway_app(engine, [path_route("report")])) as port:
        error_response(invoke(port, name="report", token=TOKEN), 403, "forbidden")
    assert executions == ["write"]


def test_gateway_service_errors_and_replica_replacement(engine):
    with serve(create_gateway_app(engine, [path_route("identity", "broken")])) as port:
        error_response(invoke(port), 404, "target_not_found")
        engine.apply_service(ServiceSpec("reports", "worker"))
        error_response(invoke(port), 409, "no_ready_replica")
        deploy(engine, "worker", Worker)
        status, first, _ = invoke(port)
        assert status == 200
        error_response(invoke(port, name="broken"), 500, "invocation_failed")
        engine.scale("worker", 0)
        wait_for(lambda: engine.memory.get_agent("worker") is None)
        error_response(invoke(port), 409, "no_ready_replica")
        engine.scale("worker", 1)
        wait_for(lambda: engine.capability_broker.is_ready("worker"))
        status, replacement, _ = invoke(port)
        assert status == 200 and replacement != first
        engine.capability_broker.close()
        error_response(invoke(port), 503, "service_unavailable")


def test_a_result_that_is_not_finite_is_a_failed_call(engine):
    class Stats(Worker):
        @capability(description="Average response time")
        def average(self) -> float:
            return math.nan

    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Stats)
    with serve(create_gateway_app(engine, [path_route("average")])) as port:
        error_response(invoke(port, name="average"), 500, "invocation_failed")

    # The caller is not told why: the history is.
    store = engine.event_bus.event_store
    (event,) = wait_for(lambda: store.last(10, event_name=CAPABILITY_INVOKED))
    assert event.data["outcome"] == "500"
    assert "at 'result': nan is not a finite number" in event.data["error"]


def test_an_expected_error_that_cannot_be_written_keeps_the_form(engine):
    class Odd(Worker):
        @capability(description="Raise what UTF-8 has not")
        def odd(self) -> str:
            raise TooLong("\ud800")

    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Odd)
    with serve(create_gateway_app(engine, [path_route("odd")])) as port:
        error_response(invoke(port, name="odd"), 500, "invocation_failed")


def test_an_expected_error_is_told_whole(engine):
    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Worker)
    with serve(create_gateway_app(engine, [path_route("refuse")])) as port:
        for data in ({"most": 80}, None):
            answer = invoke(port, name="refuse", args={"data": data is not None})
            assert answer[:2] == (
                422,
                {
                    "error": {
                        "code": "capability_error",
                        "reason": "too_long",
                        "message": "80 at most",
                        "data": data,
                    }
                },
            )


@pytest.mark.slow
@pytest.mark.parametrize("capability_timeout, gateway_timeout", [(1.5, 5), (5, 1.5)])
def test_gateway_timeout_keeps_execution_reserved_and_drops_late_reply(
    engine, capability_timeout, gateway_timeout
):
    entered = {"first": Event(), "second": Event()}
    release = {"first": Event(), "second": Event()}
    executions = []

    class Held(Worker):
        @capability(description="Hold a report", timeout=capability_timeout)
        def hold(self, name: str) -> str:
            executions.append(name)
            entered[name].set()
            assert release[name].wait(8)
            return name

        @capability(description="Hold a second report", timeout=8)
        def hold_next(self, name: str) -> str:
            return self.hold(name)

    engine.apply_service(ServiceSpec("reports", "worker"))
    deploy(engine, "worker", Held)
    routes = [path_route("hold", "identity", "hold_next")]
    with serve(create_gateway_app(engine, routes, timeout=gateway_timeout)) as port:
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                pending = pool.submit(invoke, port, name="hold", args={"name": "first"})
                assert entered["first"].wait(5)
                error_response(pending.result(6), 504, "deadline_exceeded")
                error_response(invoke(port), 429, "replicas_busy")
                engine.scale("worker", 2)
                wait_for(lambda: engine.workload("worker").ready == 2)
                second = pool.submit(
                    invoke, port, name="hold_next", args={"name": "second"}
                )
                assert entered["second"].wait(5)
                release["first"].set()
                wait_for(lambda: len(engine.capability_broker._executing) == 1)
                assert not second.done()
                release["second"].set()
                assert second.result(5)[:2] == (200, {"result": "second"})
            finally:
                for event in release.values():
                    event.set()
    assert executions == ["first", "second"]


class CrashWorker(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        directory: Path

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Identify spawned attempt")
    def identity(self) -> str:
        assert multiprocessing.get_start_method() == "spawn"
        return str(self._attempt_key)

    @capability(description="Exit during invocation", timeout=7)
    def crash(self) -> str:
        with (self.config.directory / "invoked").open("a") as stream:
            stream.write("crash\n")
        wait_for((self.config.directory / "release").exists)
        os._exit(7)


def run_exit_scenario(directory):
    multiprocessing.set_start_method("spawn")
    with running_engine() as engine:
        engine.apply_service(ServiceSpec("reports", "worker"))
        deploy(engine, "worker", CrashWorker, CrashWorker.Config(directory=directory))
        with serve(
            create_gateway_app(engine, [path_route("identity", "crash")])
        ) as port:
            status, first, _ = invoke(port)
            assert status == 200
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(invoke, port, name="crash")
                wait_for((directory / "invoked").exists)
                (directory / "release").touch()
                error_response(pending.result(8), 502, "replica_lost")

            def replacement_ready():
                status, result, _ = invoke(port)
                return status == 200 and result != first

            wait_for(replacement_ready)
            assert (directory / "invoked").read_text() == "crash\n"


@pytest.mark.slow
def test_gateway_replica_exit_is_not_replayed(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "test.test_http_gateway", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_orchestrator_owns_gateway_listener():
    from PyOrchestrate import GatewayConfig, Orchestrator

    orchestrator = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            gateway=GatewayConfig(routes=(path_route("identity"),), port=0),
        )
    )
    try:
        assert orchestrator.gateway_address is None
        orchestrator.apply_service(ServiceSpec("reports", "worker"))
        orchestrator.start()
        host, port = orchestrator.gateway_address
        assert host == "127.0.0.1" and port > 0
        orchestrator.start()
        assert orchestrator.gateway_address == (host, port)
        error_response(invoke(port), 409, "no_ready_replica")
        deploy(orchestrator, "worker", Worker)
        assert invoke(port)[0] == 200
        orchestrator.stop()
        orchestrator.join()
        assert orchestrator.gateway_address is None
        with pytest.raises(OSError):
            socket.create_connection((host, port), timeout=1)
    finally:
        orchestrator.shutdown()


def test_missing_web_extra_names_the_install_command():
    code = (
        "import sys; sys.modules['fastapi'] = None\n"
        "from PyOrchestrate import GatewayConfig, Orchestrator, RouteSpec\n"
        "route = RouteSpec('reports', path='/reports', capabilities=['identity'])\n"
        "gateway = GatewayConfig(routes=(route,), port=0)\n"
        "orchestrator = Orchestrator(Orchestrator.Config(\n"
        "    enable_command_interface=False, gateway=gateway))\n"
        "try: orchestrator.start()\n"
        "except RuntimeError as error: print(error)\n"
        "finally: orchestrator.shutdown()\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=30
    )

    assert (
        'pip install "PyOrchestrate[web] @ '
        'git+https://github.com/giulio333/PyOrchestrate.git"'
    ) in result.stdout, result.stderr


def test_gateway_bind_failure_can_retry_start():
    from PyOrchestrate import GatewayConfig, Orchestrator

    with socket.create_server(("127.0.0.1", 0)) as busy:
        host, port = busy.getsockname()
        orchestrator = Orchestrator(
            Orchestrator.Config(
                enable_command_interface=False,
                gateway=GatewayConfig(routes=(path_route("identity"),), port=port),
            )
        )
        try:
            with pytest.raises(OSError):
                orchestrator.start()
            assert orchestrator.gateway_address is None
            busy.close()
            orchestrator.start()
            assert orchestrator.gateway_address == (host, port)
            error_response(invoke(port), 404, "target_not_found")
        finally:
            orchestrator.shutdown()


@pytest.fixture
def gateway(monkeypatch, request):
    """An orchestrator with a gateway; parametrize with a token to require it."""
    from PyOrchestrate import GatewayConfig, Orchestrator

    token = getattr(request, "param", None)
    if token is not None:
        monkeypatch.setenv("TEST_GATEWAY_TOKEN", token)
    orchestrator = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            gateway=GatewayConfig(
                routes=(path_route("identity"),),
                port=0,
                auth_token_env="TEST_GATEWAY_TOKEN" if token else None,
            ),
        )
    )
    try:
        orchestrator.apply_service(ServiceSpec("reports", "worker"))
        orchestrator.start()
        deploy(orchestrator, "worker", Worker)
        yield orchestrator
    finally:
        orchestrator.shutdown()


def test_routes_can_be_replaced_while_serving(gateway):
    address = gateway.gateway_address
    port = address[1]
    assert invoke(port)[0] == 200
    replacement = path_route("identity", path="/latest")
    gateway.replace_routes([replacement])
    error_response(invoke(port), 404, "route_not_found")
    assert invoke(port, "/latest")[0] == 200
    assert gateway.gateway_address == address
    assert gateway.config.gateway.routes == (replacement,)


def test_get_follows_replaced_routes(gateway):
    port = gateway.gateway_address[1]
    assert described_names(describe(port)) == ["identity"]
    gateway.replace_routes((path_route("broken", path="/latest"),))
    error_response(describe(port), 404, "route_not_found")
    assert described_names(describe(port, "/latest")) == ["broken"]


def test_rejected_routes_leave_the_previous_ones_serving(gateway):
    port = gateway.gateway_address[1]
    effects = path_route("identity", effects=("identity",))
    for routes, reason in (
        ((path_route("identity"), path_route("broken")), "Duplicate"),
        ((effects,), "bearer token"),
        (path_route("identity"), "routes must be a list or a tuple"),
    ):
        with pytest.raises(ValueError, match=reason):
            gateway.replace_routes(routes)
    assert invoke(port)[0] == 200


@pytest.mark.parametrize("gateway", [TOKEN], indirect=True)
def test_replaced_routes_keep_requiring_the_token(gateway):
    port = gateway.gateway_address[1]
    gateway.replace_routes((path_route("identity", effects=("identity",)),))
    error_response(invoke(port), 401, "unauthorized")
    assert invoke(port, token=TOKEN)[0] == 200


def test_routes_cannot_be_replaced_without_a_gateway(engine):
    with pytest.raises(RuntimeError, match="gateway"):
        engine.replace_routes((path_route("identity"),))


if __name__ == "__main__":
    from test.test_http_gateway import run_exit_scenario as run

    run(Path(sys.argv[1]))
