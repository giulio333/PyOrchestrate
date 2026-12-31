"""Opens the back office of examples/projects/back_office and changes it as it does."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from test.submitting import free_port

PROJECT = Path(__file__).parent.parent / "examples" / "projects" / "back_office"

# A process of its own: the agents are imported as the `agents` package.
DRIVER = """
import json, sys, threading, time, urllib.request
from starter import build_back_office, make_changes
from PyOrchestrate.client import request

ADDRESS, PORT = sys.argv[1], int(sys.argv[2])

def wait_for(condition):
    deadline = time.monotonic() + 40
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.2)

def called():
    answer = request(ADDRESS, "connections", None, sender="test", timeout=15.0)
    return {(call["from"]["name"], call["service"]) for call in answer["data"]["calls"]}

def score(amount):
    body = {"capability": "score", "arguments": {"amount": amount}}
    asked = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/fraud",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.load(urllib.request.urlopen(asked, timeout=15))

if __name__ == "__main__":
    office = build_back_office(ADDRESS, PORT)
    threading.Thread(target=office.join, daemon=True).start()
    try:
        kinds = [item.workload_type for item in office.workloads()]
        print("WORKLOADS", kinds.count("deployment"), kinds.count("job"))
        for item in office.workloads():
            if item.workload_type == "deployment" and item.name != "geo-lookup":
                office.wait(item.name, timeout=40)
        print("CLEANUP", office.wait("cleanup-temp-files", timeout=40).result.name)
        wait_for(lambda: len(called()) == 4)
        print("CALLS", sorted(called()))
        print("SCORE", score(240))
        make_changes(office)
        print("ORDERS", office.wait("orders-ingest", timeout=40).ready)
        print("EMAIL", office.workload("email-dispatcher").template_revision)
    finally:
        office.shutdown()
"""


@pytest.mark.slow
def test_the_back_office_opens_with_its_troubles_and_changes(tmp_path, address):
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    result = subprocess.run(
        [sys.executable, str(driver), address, str(free_port())],
        cwd=tmp_path,
        # With the rest: Windows opens no socket without some of it.
        env={**os.environ, "PYTHONPATH": str(PROJECT)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    assert "WORKLOADS 15 8" in result.stdout
    assert "CLEANUP FAILED" in result.stdout
    for name, service in (
        ("audit-writer", "search"),
        ("orders-ingest", "fraud"),
        ("orders-ingest", "stock"),
        ("payments-webhook", "notifications"),
    ):
        assert str((name, service)) in result.stdout
    assert "'result': 48" in result.stdout
    assert "ORDERS 6" in result.stdout
    assert "EMAIL 2" in result.stdout
