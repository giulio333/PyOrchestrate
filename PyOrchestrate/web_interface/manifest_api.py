"""Read, edit and apply the configuration of an orchestrator over HTTP.

The browser holds the manifest as YAML text and never as JSON numbers, which
JavaScript would change: ``10.0`` would come back as ``10``. Text and data are
converted here. Requires the ``web`` and ``manifest`` extras.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool, StrictInt, StrictStr

from PyOrchestrate._install import install_command
from PyOrchestrate.manifest.yaml_loader import MAX_BYTES, ManifestError
from PyOrchestrate.web_interface.console_api import data_of

if TYPE_CHECKING:
    from PyOrchestrate.web_interface.server import OrchestratorClient

CHECK_TIMEOUT = 5.0
APPLY_TIMEOUT = 30.0


class DraftRequest(BaseModel):
    """Edits of the form to carry out on a text."""

    yaml: StrictStr
    edits: list[Any] = []


class PreviewRequest(BaseModel):
    """A manifest to compare with what is running."""

    yaml: StrictStr
    expected_generation: StrictInt
    expected_instance: StrictStr | None = None
    expected_jobs: dict[str, StrictStr | None] | None = None
    """The ``jobs`` of the preview to apply."""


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
            f"{install_command('web', 'manifest')}",
        ) from error


def _parse(text: str) -> dict[str, object]:
    from PyOrchestrate.manifest.strict_yaml import StrictYAMLError, parse_mapping

    if len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
        raise ManifestError(f"larger than {MAX_BYTES} bytes")
    try:
        return parse_mapping(text)
    except StrictYAMLError as error:
        raise ManifestError(str(error)) from error


class _Answer(JSONResponse):
    """JSON in ASCII: a text may hold characters that have no UTF-8 form."""

    def render(self, content: Any) -> bytes:
        return json.dumps(content, allow_nan=False).encode("ascii")


def _state(data: dict[str, Any], allow_control: bool) -> dict[str, Any]:
    from PyOrchestrate.manifest.editing import view_document
    from PyOrchestrate.manifest.strict_yaml import format_mapping

    document = data.pop("document")
    if job := data.get("job"):
        entries = {"jobs": {job["name"]: job.pop("entry")}}
        job["view"] = view_document(entries)["jobs"][job["name"]]  # type: ignore[index]
    writable = data.pop("writable", True)
    read_only = None
    if not allow_control:
        read_only = "Start pyorchestrate-web with --allow-control to change anything."
    elif not writable:
        read_only = (
            "The orchestrator does not allow the console to apply a manifest: name "
            "'console' in its command permissions, for instance with "
            "console: development."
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
    """Register the endpoints of the Manifest page.

    Args:
        app: The web interface.
        client: Sends the commands to the orchestrator.
        allow_control: Whether to allow previews and changes.
        auth: The dependency that checks the token, if any.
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
            "expected_instance": body.expected_instance,
            "expected_jobs": body.expected_jobs,
        }
        # Any answer will do: it tells a wrong address from a slow apply.
        client.send_command("commands", timeout=CHECK_TIMEOUT)
        try:
            answer = client.send_command(
                "apply_manifest", [document, options], timeout=APPLY_TIMEOUT
            )
            return data_of(answer)
        except HTTPException as error:
            if error.status_code != 503:
                raise
            late = f"No answer within {APPLY_TIMEOUT:g} s"
            if dry_run:
                raise HTTPException(503, late) from error
            raise HTTPException(
                504, f"{late}: the changes may have been applied"
            ) from error

    @app.get("/api/manifest", dependencies=protected)
    def get_manifest(job: str | None = None) -> _Answer:
        """Return what is running as a manifest, with what surrounds it.

        Args:
            job: The name of a Job to describe too, one the manifest leaves out as well.
        """
        with _reported():
            # Imported before asking: without YAML the answer would be useless.
            import PyOrchestrate.manifest.strict_yaml  # noqa: F401

            answer = client.send_command(
                "get_manifest", [] if job is None else [job], timeout=CHECK_TIMEOUT
            )
            data = data_of(answer)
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
