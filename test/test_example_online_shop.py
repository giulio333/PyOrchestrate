"""Opens the shop of examples/projects/online_shop, empties it and fills it again."""

import os
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).parent.parent / "examples" / "projects" / "online_shop"

# A process of its own: the agents are imported as the `agents` package.
DRIVER = """
import sys, threading, time
from starter import build_shop
from PyOrchestrate.client import request

ADDRESS = sys.argv[1]

def send(command, args=None):
    return request(ADDRESS, command, args, sender="test", timeout=15.0)

def invoke(service, capability, **args):
    return send("invoke", [service, capability, args])

def wait_for(condition):
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.2)

def empty_warehouse():
    # In one go: a piece at a time took 20 seconds.
    left = invoke("warehouse", "add_stock", quantity=0)["data"]["result"]
    if left:
        invoke("warehouse", "take_stock", quantity=left)
    return not left

def order():
    return invoke("checkout", "place_order", quantity=1)

if __name__ == "__main__":
    shop = build_shop(ADDRESS)
    threading.Thread(target=shop.join, daemon=True).start()
    try:
        print("CUSTOMERS AT START", shop.workload("customer").desired_replicas)
        for name in ("checkout", "customer", "restock-warehouse"):
            print(name, "NEEDS", *shop.workload(name).depends_on)
        shop.scale("customer", 1)
        # The call is refused until the warehouse is ready.
        wait_for(
            lambda: invoke("warehouse", "add_stock", quantity=0)["status"] == "success"
        )
        # One customer takes at most three pieces at once: below 98, it bought.
        wait_for(
            lambda: invoke("warehouse", "add_stock", quantity=0)["data"]["result"] < 100
        )
        wait_for(lambda: order()["status"] == "success")
        print("RESTOCKS AT START", shop.workload("restock-warehouse").attempts_started)
        shop.scale("customer", 0)
        wait_for(empty_warehouse)
        failed = order()
        print("FAILURE", failed["reason"], failed["error_data"])
        shop.run_job("restock-warehouse")
        wait_for(lambda: order()["status"] == "success")
        print("SOLD AGAIN")
    finally:
        shop.shutdown()
"""


def test_the_shop_reports_a_failed_order_and_sells_again(tmp_path, address):
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    result = subprocess.run(
        [sys.executable, str(driver), address],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(PROJECT)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    assert "CUSTOMERS AT START 0" in result.stdout
    assert "checkout NEEDS warehouse" in result.stdout
    assert "customer NEEDS checkout" in result.stdout
    assert "restock-warehouse NEEDS warehouse" in result.stdout
    assert "RESTOCKS AT START 0" in result.stdout
    assert "FAILURE out_of_stock {'left': 0}" in result.stdout
    assert "SOLD AGAIN" in result.stdout
