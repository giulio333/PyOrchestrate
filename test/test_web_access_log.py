"""An open console must not fill the access log with its readings."""

from http.client import HTTPConnection
import logging
import os
import socket
import subprocess
import sys

import pytest

from PyOrchestrate.web_interface.server import _worth_logging
from test.test_workload_lifecycle import wait_for


def record(method: str, path: str, status: int) -> logging.LogRecord:
    """An access record with the arguments uvicorn gives it."""
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:50000", method, path, "1.1", status),
        None,
    )


@pytest.mark.parametrize(
    "method, path, status, kept",
    [
        ("GET", "/api/workloads", 200, False),
        ("GET", "/api/history?last=1000000&after_seq=12", 200, False),
        ("GET", "/api/workloads/ghost", 404, True),
        ("GET", "/api/agents", 503, True),
        ("POST", "/api/workloads/export/cancel", 200, True),
        ("GET", "/", 200, True),
        ("GET", "/history", 200, True),
        ("GET", "/assets/index.js", 200, True),
    ],
)
def test_only_the_readings_that_succeed_are_left_out(method, path, status, kept):
    assert bool(_worth_logging(record(method, path, status))) is kept


def status_of(port: int, path: str) -> int:
    connection = HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        connection.request("GET", path)
        return connection.getresponse().status
    finally:
        connection.close()


def listening(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def test_the_server_leaves_them_out_of_its_log(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    log = tmp_path / "server.log"
    command = [sys.executable, "-m", "PyOrchestrate.web_interface.server"]
    with log.open("w") as stream:
        server = subprocess.Popen(
            [*command, "--port", str(port)],
            stdout=stream,
            stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        try:
            wait_for(lambda: listening(port))
            assert status_of(port, "/api/health") == 200
            assert status_of(port, "/api/nothing") == 404
            wait_for(lambda: "/api/nothing" in log.read_text())
        finally:
            server.terminate()
            server.wait(8)

    assert "/api/health" not in log.read_text(), log.read_text()
