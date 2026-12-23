"""Read, edit and apply the configuration of an orchestrator over HTTP.

The browser holds the manifest as YAML text and never as JSON numbers, which
JavaScript would change: ``10.0`` would come back as ``10``. Text and data are
converted here. Requires the ``web`` and ``manifest`` extras.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, StrictBool, StrictInt, StrictStr

from PyOrchestrate.manifest.yaml_loader import MAX_BYTES, ManifestError

if TYPE_CHECKING:
    from PyOrchestrate.web_interface.server import OrchestratorClient

CHECK_TIMEOUT = 5.0
_STATIC = Path(__file__).parent / "static"
_PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "Cache-Control": "no-cache",
}
APPLY_TIMEOUT = 30.0


class DraftRequest(BaseModel):
    """Edits of the form to carry out on a text."""

    yaml: StrictStr
    edits: list[Any] = []


class PreviewRequest(BaseModel):
    """A manifest to compare with what is running."""

    yaml: StrictStr
    expected_generation: StrictInt


class ApplyRequest(PreviewRequest):
    """A manifest to apply."""

    prune: StrictBool


@contextmanager
def _reported() -> Iterator[None]:
    """Turn the errors of a manifest into HTTP ones."""
    try:
        yield
    except ManifestError as error:
        raise HTTPException(400, str(error)) from error
    except ModuleNotFoundError as error:
        if error.name != "yaml":
            raise
        raise HTTPException(
            501,
            "This page requires the 'manifest' extra: "
            "pip install 'PyOrchestrate[web,manifest]'",
        ) from error


def _parse(text: str) -> dict[str, object]:
    from PyOrchestrate.manifest.strict_yaml import StrictYAMLError, parse_mapping

    if len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
        raise ManifestError(f"larger than {MAX_BYTES} bytes")
    try:
        return parse_mapping(text)
    except StrictYAMLError as error:
        raise ManifestError(str(error)) from error


def _send(
    client: "OrchestratorClient", command: str, args: list, timeout: float
) -> dict[str, Any]:
    answer = client.send_command(command, args, timeout=timeout)
    if answer.get("status") != "success":
        raise HTTPException(
            answer.get("code") or 500, answer.get("error") or "Unknown error"
        )
    return answer["data"]


class _Answer(JSONResponse):
    """JSON in ASCII: a text may hold characters that have no UTF-8 form."""

    def render(self, content: Any) -> bytes:
        return json.dumps(content, allow_nan=False).encode("ascii")


def _state(data: dict[str, Any], allow_control: bool) -> dict[str, Any]:
    from PyOrchestrate.manifest.editing import view_document
    from PyOrchestrate.manifest.strict_yaml import format_mapping

    document = data.pop("document")
    writable = data.pop("writable", True)
    read_only = None
    if not allow_control:
        read_only = "Start pyorchestrate-web with --allow-control to change anything."
    elif not writable:
        read_only = (
            "The orchestrator does not allow the apply_manifest command: a manifest "
            "needs commands with allow: development."
        )
    return {
        **data,
        "yaml": format_mapping(document),
        "view": view_document(document),
        "can_apply": read_only is None,
        "read_only": read_only,
    }


def _edit(body: DraftRequest) -> dict[str, Any]:
    from PyOrchestrate.manifest.editing import apply_edits, view_document
    from PyOrchestrate.manifest.strict_yaml import format_mapping

    document = _parse(body.yaml)
    if not body.edits:
        # As written, comments included.
        return {"yaml": body.yaml, "view": view_document(document)}
    document = apply_edits(document, body.edits)
    return {"yaml": format_mapping(document), "view": view_document(document)}


def add_manifest_routes(
    app: FastAPI,
    client: "OrchestratorClient",
    *,
    allow_control: bool,
    auth: Callable | None,
) -> None:
    """Register the page and the endpoints it uses.

    Args:
        app: The web interface.
        client: Sends the commands to the orchestrator.
        allow_control: Whether to allow previews and changes.
        auth: The dependency that checks the token, if any. The page itself is
            open, because it holds no data, and asks for the token.
    """
    protected = [Depends(auth)] if auth is not None else []

    def send_manifest(body: PreviewRequest, *, dry_run: bool, prune: bool) -> dict:
        if not allow_control:
            raise HTTPException(403, "Workload control is disabled")
        with _reported():
            document = _parse(body.yaml)
        options = {
            "dry_run": dry_run,
            "prune": prune,
            "expected_generation": body.expected_generation,
        }
        # Any answer will do: it tells a wrong address from a slow apply.
        client.send_command("commands", timeout=CHECK_TIMEOUT)
        try:
            return _send(client, "apply_manifest", [document, options], APPLY_TIMEOUT)
        except HTTPException as error:
            if error.status_code != 503:
                raise
            late = f"No answer within {APPLY_TIMEOUT:g} s"
            if dry_run:
                raise HTTPException(503, late) from error
            raise HTTPException(
                504, f"{late}: the changes may have been applied"
            ) from error

    @app.get("/manifest", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(_STATIC / "manifest.html", headers=_PAGE_HEADERS)

    @app.get("/manifest/manifest.css", include_in_schema=False)
    def style() -> FileResponse:
        return FileResponse(_STATIC / "manifest.css", headers=_PAGE_HEADERS)

    @app.get("/manifest/manifest.js", include_in_schema=False)
    def script() -> FileResponse:
        return FileResponse(_STATIC / "manifest.js", headers=_PAGE_HEADERS)

    @app.get("/api/manifest", dependencies=protected)
    def get_manifest() -> _Answer:
        """Return what is running as a manifest, with what surrounds it."""
        with _reported():
            # Imported before asking: without YAML the answer would be useless.
            import PyOrchestrate.manifest.strict_yaml  # noqa: F401

            data = _send(client, "get_manifest", [], CHECK_TIMEOUT)
            return _Answer(_state(data, allow_control))

    @app.post("/api/manifest/draft", dependencies=protected)
    def edit_draft(body: DraftRequest) -> _Answer:
        """Check a text and carry out the edits of the form on it."""
        with _reported():
            return _Answer(_edit(body))

    @app.post("/api/manifest/preview", dependencies=protected)
    def preview(body: PreviewRequest) -> dict[str, Any]:
        """Return what applying a manifest would change, removals included."""
        return send_manifest(body, dry_run=True, prune=True)

    @app.post("/api/manifest/apply", dependencies=protected)
    def apply(body: ApplyRequest) -> dict[str, Any]:
        """Apply a manifest."""
        return send_manifest(body, dry_run=False, prune=body.prune)
