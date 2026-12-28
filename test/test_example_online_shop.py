"""Opens the shop of examples/projects/online_shop, empties it and fills it again."""

import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).parent.parent / "examples" / "projects" / "online_shop"

# A process of its own: the agents are imported as the `agents` package.
DRIVER = """
import threading, time
from starter import build_shop
from PyOrchestrate.client import request

ADDRESS = "tcp://127.0.0.1:5751"

def send(command, args=None):
    return request(ADDRESS, command, args, sender="test", timeout=15.0)

def invoke(service, capability, **args):
    return send("invoke", [service, capability, args])

def wait_for(condition):
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.2)

def order():
    return invoke("orders", "buy", order_id="test", quantity=1)

if __name__ == "__main__":
    shop = build_shop(ADDRESS)
    threading.Thread(target=shop.join, daemon=True).start()
    try:
        # A card or a courier can fail: ask until an order goes through.
        wait_for(lambda: order()["status"] == "success")
        shop.scale("customer", 0)
        wait_for(
            lambda: invoke("inventory", "take", quantity=1)["reason"] == "out_of_stock"
        )
        failed = order()
        print("FAILURE", failed["reason"], failed["error_data"])
        shop.run_job("load-warehouse")
        wait_for(lambda: order()["status"] == "success")
        print("SOLD AGAIN")
    finally:
        shop.shutdown()
"""


def test_the_shop_reports_a_failed_order_and_sells_again(tmp_path):
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    result = subprocess.run(
        [sys.executable, str(driver)],
        cwd=tmp_path,
        env={"PYTHONPATH": str(PROJECT)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    assert "FAILURE out_of_stock {'left': 0}" in result.stdout
    assert "SOLD AGAIN" in result.stdout
