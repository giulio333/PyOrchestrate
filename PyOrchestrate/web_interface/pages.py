"""Serve the pages of the web console.

The pages are one React application, built from ``frontend/`` into ``app/``.
They hold no data, so they need no token: the API they read does. Requires the
``web`` extra.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

_APP = Path(__file__).parent / "app"
_PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; font-src 'self'; img-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
    "Cache-Control": "no-cache",
}
# The names of the built files change with their content.
_ASSET_HEADERS = {"Cache-Control": "public, max-age=31536000, immutable"}
_NOT_BUILT = "The console was not built: run npm run build in frontend/"


def add_page_routes(app: FastAPI, folder: Path = _APP) -> None:
    """Register the pages of the console and the files they load.

    Args:
        app: The web interface.
        folder: Where the built console is.
    """

    # Monitors ask with HEAD: FileResponse answers it without the body.
    def get(path: str):
        return app.api_route(path, methods=["GET", "HEAD"], include_in_schema=False)

    @get("/")
    @get("/history")
    @get("/logs")
    @get("/manifest")
    @get("/map")
    @get("/workloads/{name:path}")
    @get("/agents")
    @get("/agents/{name:path}")
    def page() -> FileResponse:
        index = folder / "index.html"
        if not index.is_file():
            raise HTTPException(503, _NOT_BUILT)
        return FileResponse(index, headers=_PAGE_HEADERS)

    @get("/assets/{name}")
    def asset(name: str) -> FileResponse:
        # A name is looked up among the files there are, never made into a path:
        # it may be too long for one, or lead elsewhere. Listed at each request,
        # as the console can be built again under a running server.
        assets = folder / "assets"
        files = assets.iterdir() if assets.is_dir() else ()
        file = next((file for file in files if file.name == name), None)
        if file is None or not file.is_file():
            raise HTTPException(404, "Not Found")
        return FileResponse(file, headers=_ASSET_HEADERS)
