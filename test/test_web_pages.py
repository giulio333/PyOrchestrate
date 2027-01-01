"""The pages of the web console, as served to a browser."""

import re

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from PyOrchestrate.web_interface.pages import add_page_routes
from PyOrchestrate.web_interface.server import WebServerConfig, create_app
from test.submitting import free_port

PAGES = [
    "/",
    "/history",
    "/logs",
    "/manifest",
    "/map",
    "/workloads/collector",
    "/workloads/a/b%20c",
    "/agents",
    "/agents/app.Worker",
    "/agents/app.made.%3Clocals%3E.Made%232",
]
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; font-src 'self'; img-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)
IMMUTABLE = "public, max-age=31536000, immutable"


@pytest.fixture
def client():
    # No orchestrator: the pages hold no data.
    config = WebServerConfig(
        socket_path=f"tcp://127.0.0.1:{free_port()}",
        enable_auth=True,
        auth_token="right",
    )
    with TestClient(create_app(config), base_url="http://localhost") as client:
        yield client


def referenced_assets(html: str) -> list[str]:
    return re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)


@pytest.mark.parametrize("path", PAGES)
def test_pages_need_no_token_and_forbid_everything_else(client, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["cache-control"] == "no-cache"
    assert '<div id="root">' in response.text


def test_the_page_has_nothing_inline(client):
    html = client.get("/").text
    scripts = re.findall(r"<script\b[^>]*>", html)
    assert scripts and all(" src=" in tag for tag in scripts)
    assert "<style" not in html and "style=" not in html


def test_assets_are_cached_for_good(client):
    assets = referenced_assets(client.get("/").text)
    assert {name.rsplit(".", 1)[1] for name in assets} >= {"js", "css", "svg"}
    for name in assets:
        response = client.get(name)
        assert response.status_code == 200, name
        assert response.headers["cache-control"] == IMMUTABLE


@pytest.mark.parametrize(
    "path",
    [
        "/api/nope",
        "/history/x",
        "/manifest/manifest.js",
        "/assets/nope.js",
        "/assets/%2e%2e",
        "/nope",
    ],
)
def test_other_paths_are_not_the_page(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert "immutable" not in response.headers.get("cache-control", "")


@pytest.mark.parametrize("name", ["x" * 300, "..%5C..%5Cpages.py", "%00"])
def test_only_the_names_in_assets_are_served(client, name):
    assert client.get(f"/assets/{name}").status_code == 404


def test_a_name_with_backslashes_does_not_leave_the_assets(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "secret").write_text("secret")
    app = FastAPI()
    add_page_routes(app, tmp_path)
    with TestClient(app) as client:
        assert client.get("/assets/..%5Csecret").status_code == 404


@pytest.mark.parametrize("path", PAGES + ["an asset"])
def test_head_answers_like_get_without_a_body(client, path):
    if path == "an asset":
        path = referenced_assets(client.get("/").text)[0]
    got, asked = client.get(path), client.head(path)
    assert asked.status_code == 200
    assert asked.content == b""
    for name in ("content-type", "content-length", "cache-control"):
        assert asked.headers[name] == got.headers[name]
    assert asked.headers.get("content-security-policy") == got.headers.get(
        "content-security-policy"
    )


def test_the_api_reference_still_answers(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_a_missing_build_says_how_to_make_it(tmp_path):
    app = FastAPI()
    add_page_routes(app, tmp_path)
    with TestClient(app) as client:
        for path in ("/", "/history", "/manifest", "/workloads/a", "/agents"):
            response = client.get(path)
            assert response.status_code == 503
            assert response.json()["detail"] == (
                "The console was not built: run npm run build in frontend/"
            )
        assert client.get("/assets/index.js").status_code == 404
