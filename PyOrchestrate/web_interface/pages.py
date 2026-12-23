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

    @app.get("/", include_in_schema=False)
    @app.get("/history", include_in_schema=False)
    @app.get("/workloads/{name:path}", include_in_schema=False)
    def page() -> FileResponse:
        index = folder / "index.html"
        if not index.is_file():
            raise HTTPException(503, _NOT_BUILT)
        return FileResponse(index, headers=_PAGE_HEADERS)

    @app.get("/assets/{name}", include_in_schema=False)
    def asset(name: str) -> FileResponse:
        file = folder / "assets" / name
        if not file.is_file():
            raise HTTPException(404, "Not Found")
        return FileResponse(file, headers=_ASSET_HEADERS)
