"""The web server answers only to its own names, and to addresses.

A site can point a name of its own at 127.0.0.1: to the browser its pages are then of the
same origin as the console, so the checks on the origin let them through.
"""

from http.client import HTTPConnection
import os
import subprocess
import sys

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from PyOrchestrate.web_interface import server
from PyOrchestrate.web_interface.server import WebServerConfig, create_app
from test.submitting import free_port
from test.test_http_gateway import serve
from test.test_web_access_log import listening
from test.test_web_origin import call, console
from test.test_workload_lifecycle import wait_for


def status_for(name: str, path: str = "/api/health", **config) -> int:
    with TestClient(create_app(WebServerConfig(**config))) as client:
        return client.get(path, headers={"Host": name}).status_code


def test_a_site_with_a_name_that_leads_here_changes_nothing():
    site = {"Host": "evil.example:8000", "Origin": "http://evil.example:8000"}
    with console() as (engine, port):
        status, text, _ = call(port, Content_Type="application/json", **site)
        job = engine.workload("export")

    assert status == 400, text
    assert (job.result, job.active) == (None, 1)


@pytest.mark.parametrize("path", ["/", "/api/workloads", "/docs", "/assets/x.js"])
def test_a_site_with_a_name_that_leads_here_reads_nothing(path):
    assert status_for("evil.example", path) == 400


def test_the_refusal_says_what_to_add():
    with TestClient(create_app(WebServerConfig())) as client:
        response = client.get("/", headers={"Host": "Console.example.com:8000"})

    assert "--allowed-host console.example.com" in response.json()["detail"]


def test_a_preflight_is_refused_too():
    asked = {"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"}
    with TestClient(create_app(WebServerConfig())) as client:
        response = client.options("/", headers={"Host": "evil.example", **asked})

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost:8000",
        "LocalHost.",
        "127.0.0.1",
        "127.0.0.1:8000",
        "[::1]",
        "[::1]:8000",
        "[0:0:0:0:0:0:0:1]:8000",
        # The address of this computer, from a phone. No site can take it.
        "192.168.1.4:8000",
        "[fd00::4]:8000",
    ],
)
def test_the_loopback_name_and_every_address_are_accepted(host):
    assert status_for(host) == 200


@pytest.mark.parametrize(
    "host",
    [
        "",
        ":8000",
        "evil.example",
        "localhost.evil.example",
        "127.0.0.1.evil.example",
        "evil.example:127.0.0.1",
        "evil.example@localhost",
        "localhost/evil.example",
        "localhost:port",
        "localhost..",
        "::1",
        "[::1",
        "[::1].evil.example",
        "[localhost]",
    ],
)
def test_anything_else_is_refused(host):
    assert status_for(host) == 400


@pytest.mark.parametrize("hosts", [[], ["localhost", "evil.example"]])
def test_a_request_has_exactly_one_host(hosts):
    with serve(create_app(WebServerConfig())) as port:
        connection = HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            connection.putrequest("GET", "/api/health", skip_host=True)
            for host in hosts:
                connection.putheader("Host", host)
            connection.endheaders()
            assert connection.getresponse().status == 400
        finally:
            connection.close()


def test_the_name_it_listens_on_is_accepted():
    assert status_for("console.example.com:8000", host="Console.Example.com") == 200
    assert status_for("other.example.com:8000", host="console.example.com") == 400


@pytest.mark.parametrize("host", ["", "0.0.0.0", "::"])
def test_listening_on_every_address_accepts_no_other_name(host):
    assert status_for("evil.example", host=host) == 400
    assert status_for("", host=host) == 400


def test_other_names_are_accepted_when_told():
    names = {"allowed_hosts": ["Console.Example.com", "my_service"]}

    assert status_for("console.example.com", **names) == 200
    assert status_for("my_service:8000", **names) == 200
    assert status_for("localhost", **names) == 200
    assert status_for("sub.console.example.com", **names) == 400


@pytest.mark.parametrize(
    "name",
    ["", "*", "*.example.com", "https://example.com", "example.com:8000", "a b", "a/"],
)
def test_what_is_not_a_name_is_not_taken_for_one(name, capsys, monkeypatch):
    with pytest.raises(ValidationError, match="is not a host name"):
        WebServerConfig(allowed_hosts=[name])

    monkeypatch.setattr(sys, "argv", ["pyorchestrate-web", "--allowed-host", name])
    with pytest.raises(SystemExit):
        server.main()
    assert "is not a host name" in capsys.readouterr().err


def ask(port: int, **headers: str) -> int:
    return call(port, "/api/health", method="GET", **headers)[0]


def test_the_command_takes_names_and_a_token_from_the_environment():
    """The token is not on the command line, which every user of the machine can read."""
    port = free_port()
    command = [sys.executable, "-m", "PyOrchestrate.web_interface.server"]
    names = ["--allowed-host", "one.example.com", "--allowed-host", "two.example.com"]
    token = ["--enable-auth", "--auth-token-env", "CONSOLE_TOKEN"]
    process = subprocess.Popen(
        [*command, "--port", str(port), *names, *token],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "CONSOLE_TOKEN": "sesame"},
    )
    try:
        wait_for(lambda: listening(port))
        for name in ("one.example.com", "two.example.com"):
            assert ask(port, Host=name, Authorization="Bearer sesame") == 200
            assert ask(port, Host=name, Authorization="Bearer wrong") == 401
        assert ask(port, Host="evil.example", Authorization="Bearer sesame") == 400
    finally:
        process.terminate()
        process.wait(8)


@pytest.mark.parametrize("value", [None, ""])
def test_a_variable_without_a_token_stops_the_command(value, capsys, monkeypatch):
    monkeypatch.delenv("CONSOLE_TOKEN", raising=False)
    if value is not None:
        monkeypatch.setenv("CONSOLE_TOKEN", value)
    arguments = ["--enable-auth", "--auth-token-env", "CONSOLE_TOKEN"]
    monkeypatch.setattr(sys, "argv", ["pyorchestrate-web", *arguments])

    with pytest.raises(SystemExit):
        server.main()

    assert "CONSOLE_TOKEN" in capsys.readouterr().err


@pytest.mark.parametrize("configured", ["secret", "", None])
@pytest.mark.parametrize("sent", ["wrong", "s\u00e9same", ""])
def test_a_wrong_token_is_refused_whatever_it_is(configured, sent):
    config = WebServerConfig(enable_auth=True, auth_token=configured)
    headers = {"Host": "localhost", "Authorization": f"Bearer {sent}".encode("latin-1")}
    with TestClient(create_app(config)) as client:
        assert client.get("/api/health", headers=headers).status_code in (401, 403)
