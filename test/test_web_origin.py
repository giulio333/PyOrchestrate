"""A page of another site must not change the system through the browser."""

from collections.abc import Iterator
from contextlib import contextmanager
from http.client import HTTPConnection
import json

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.web_interface.server import WebServerConfig, create_app
from test.test_http_gateway import serve
from test.test_web_console import running
from test.test_workload_lifecycle import wait_for

EVIL = "http://evil.example"
ALLOWED = "http://localhost:3000"
CANCEL = "/api/workloads/export/cancel"


class Export(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


@contextmanager
def console() -> Iterator[tuple[Orchestrator, int]]:
    """A running Job and a real web server that may cancel it."""
    with running({"console": "development"}) as engine:
        engine.apply(JobSpec("export", AgentTemplate(Export)))
        wait_for(lambda: engine.workload("export").active)
        config = WebServerConfig(
            socket_path=engine.config.command_zmq_address, allow_control=True
        )
        with serve(create_app(config)) as port:
            yield engine, port


def call(port, path=CANCEL, *, method="POST", body=None, **headers):
    connection = HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        named = {key.replace("_", "-"): value for key, value in headers.items()}
        connection.request(method, path, body=body, headers=named)
        response = connection.getresponse()
        return response.status, response.read().decode(), response.headers
    finally:
        connection.close()


@pytest.mark.parametrize(
    "content_type",
    [
        None,
        "text/plain",
        "application/x-www-form-urlencoded",
        "multipart/form-data; boundary=x",
        # A browser sends this across sites without asking: the type is text/plain.
        "text/plain; x=application/json",
    ],
)
def test_a_change_asked_by_another_site_is_refused(content_type):
    headers = {"Content_Type": content_type} if content_type else {}
    with console() as (engine, port):
        status, text, _ = call(port, Origin=EVIL, **headers)
        job = engine.workload("export")

    assert status == 415, text
    assert "Content-Type: application/json" in text
    assert (job.result, job.active) == (None, 1)


@pytest.mark.parametrize(
    "headers",
    [
        # The console: the origin of the server itself.
        {"Origin": "own", "Content_Type": "application/json"},
        {"Origin": ALLOWED, "Content_Type": "application/json; charset=utf-8"},
        # A program, such as curl without a body.
        {},
    ],
    ids=["console", "allowed origin", "curl"],
)
def test_a_change_asked_by_the_console_or_a_program_is_carried_out(headers):
    with console() as (engine, port):
        if headers.get("Origin") == "own":
            headers = {**headers, "Origin": f"http://127.0.0.1:{port}"}
        status, text, _ = call(port, **headers)
        result = wait_for(lambda: engine.workload("export").result)

    assert (status, result.value) == (200, "cancelled"), text


def test_the_preflight_of_another_site_is_refused():
    asked = {
        "Access_Control_Request_Method": "POST",
        "Access_Control_Request_Headers": "content-type",
    }
    with console() as (_, port):
        other, _, refused = call(port, method="OPTIONS", Origin=EVIL, **asked)
        known, _, granted = call(port, method="OPTIONS", Origin=ALLOWED, **asked)

    assert other == 400
    assert "access-control-allow-origin" not in refused
    assert (known, granted["access-control-allow-origin"]) == (200, ALLOWED)


def test_an_allowed_origin_can_read_why_it_was_refused():
    with console() as (_, port):
        status, _, headers = call(port, Origin=ALLOWED, Content_Type="text/plain")

    assert (status, headers["access-control-allow-origin"]) == (415, ALLOWED)


def test_the_page_of_the_api_cancels_with_the_type_a_browser_needs():
    with console() as (engine, port):
        status, text, _ = call(port, "/openapi.json", method="GET")
        paths = json.loads(text)["paths"]
        declared = paths["/api/workloads/{name}/cancel"]["post"].get("requestBody")
        # What "Try it out" on /docs sends for that declaration.
        sent, answer, _ = call(
            port,
            body="{}",
            Origin=f"http://127.0.0.1:{port}",
            Content_Type="application/json",
        )
        result = wait_for(lambda: engine.workload("export").result)

    assert status == 200
    assert declared == {
        "required": False,
        "content": {"application/json": {"schema": {"type": "object"}}},
    }
    assert (sent, result.value) == (200, "cancelled"), answer
