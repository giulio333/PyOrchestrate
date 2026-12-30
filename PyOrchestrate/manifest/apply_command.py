"""``pyorchestrate apply``: send a manifest to the process running the old one."""

import argparse
from collections.abc import Mapping
import json
from time import monotonic, sleep
from typing import Any

from PyOrchestrate._cli_address import (
    answers,
    find_address,
    show_unreachable,
    warn_of_manifest,
)
from PyOrchestrate._cli_screen import show_failure
from PyOrchestrate.client import OrchestratorUnavailable, request
from PyOrchestrate.manifest.yaml_loader import load_manifest

_ANSWER_TIMEOUT = 5.0
_APPLY_TIMEOUT = 30.0
_POLL = 0.2


def _call(address: str, command: str, args: list[Any], timeout: float) -> Any:
    answer = request(address, command, args, sender="cli", timeout=timeout)
    if answer.get("status") != "success":
        raise RuntimeError(answer.get("error") or "Unknown error")
    return answer.get("data")


def _send(address: str, document: Mapping[str, object], options: dict) -> dict:
    try:
        # Any answer will do: it tells a wrong address from a slow apply.
        request(address, "commands", sender="cli", timeout=_ANSWER_TIMEOUT)
    except OrchestratorUnavailable as error:
        raise RuntimeError(
            f"No answer from {address} within {_ANSWER_TIMEOUT:g} s"
        ) from error
    try:
        return _call(address, "apply_manifest", [document, options], _APPLY_TIMEOUT)
    except OrchestratorUnavailable as error:
        raise RuntimeError(
            f"No answer within {_APPLY_TIMEOUT:g} s; the manifest may have been "
            "applied. Run apply again to find out"
        ) from error


def _format(result: dict) -> str:
    rows = [
        (item["kind"], item["name"], item["action"], item["detail"])
        for item in result["changes"]
    ]
    widths = [max((len(row[column]) for row in rows), default=0) for column in range(3)]
    lines = [
        "  ".join([*(cell.ljust(width) for cell, width in zip(row, widths)), row[3]])
        for row in rows
    ]
    generation = f"(generation {result['generation']})"
    if not rows:
        lines.append(f"No changes {generation}")
    elif result["dry_run"]:
        lines.append(f"Dry run: nothing was applied {generation}")
    else:
        lines.append(f"Manifest applied {generation}")
    return "\n".join(line.rstrip() for line in lines)


def _is_ready(status: dict) -> bool:
    return (
        status["stopping"] == 0
        and status["available"] == status["desired_replicas"]
        and all(
            item["revision"] == status["template_revision"]
            for item in status["instance_revisions"]
        )
    )


def _wait(address: str, names: list[str], seconds: float) -> None:
    """Return once every Deployment runs only replicas of its template that stay ready."""
    deadline = monotonic() + seconds
    while True:
        waiting = []
        for name in names:
            status = _call(address, "workload_status", [name], _ANSWER_TIMEOUT)
            if not _is_ready(status):
                ready = f"{status['available']}/{status['desired_replicas']}"
                missing = "".join(
                    f", {item['name']} {item['reason']}"
                    for item in status.get("waiting_for", ())
                )
                waiting.append(f"{name} ({ready} ready{missing})")
        if not waiting:
            return
        if monotonic() >= deadline:
            raise RuntimeError(f"not ready after {seconds:g} s: {', '.join(waiting)}")
        sleep(_POLL)


def execute_apply(args: argparse.Namespace) -> int:
    """Carry out ``apply`` and return the exit status."""
    try:
        document = load_manifest(args.file)
        address = find_address(args.socket, args.file)
        warn_of_manifest(address)
        if not answers(address.url):
            show_unreachable(address, error=True)
            return 1
        options = {
            "dry_run": args.dry_run,
            "prune": args.prune,
            "expected_generation": args.if_generation,
        }
        result = _send(address.url, document, options)
        table = args.format == "table"
        print(_format(result) if table else json.dumps(result, indent=2), flush=True)
        if args.wait is not None and not args.dry_run:
            deployments = document.get("deployments", {})
            assert isinstance(deployments, dict)  # accepted by the orchestrator
            _wait(address.url, list(deployments), args.wait)
            if table and deployments:
                print("Every Deployment is ready")
    except Exception as error:
        show_failure(str(error), error=True)
        return 1
    return 0
