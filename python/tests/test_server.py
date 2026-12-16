import http.client
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from http import HTTPStatus
from pathlib import Path
from threading import Thread

import pytest

from monoview._server import (
    _create_html_handler,
    _resolve_fallback_path,
    _StaticHandler,
    _ThreadingHTTPServer,
)


class _TestClient:
    def __init__(self, port: int) -> None:
        self._port = port

    def request(self, method: str, target: str) -> tuple[int, bytes, dict[str, str]]:
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=5)
        try:
            conn.request(method, target)
            resp = conn.getresponse()
            body = resp.read()
            headers = {k.lower(): v for k, v in resp.getheaders()}
        finally:
            conn.close()
        return resp.status, body, headers


@contextmanager
def _serve(handler: type | partial) -> Generator[_TestClient]:
    server = _ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield _TestClient(port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def site_root(tmp_path: Path) -> Path:
    root = tmp_path / "site"
    root.mkdir()
    (tmp_path / "secret.html").write_text("TOP SECRET", encoding="utf-8")
    (root / "index.html").write_text("<h1>Home</h1>", encoding="utf-8")
    (root / "about.html").write_text("<h1>About</h1>", encoding="utf-8")
    (root / "404.html").write_text("<h1>Custom 404</h1>", encoding="utf-8")
    (root / "app.js").write_text("console.log('ok');", encoding="utf-8")

    docs = root / "docs"
    docs.mkdir()
    (docs / "index.html").write_text("<h1>Docs</h1>", encoding="utf-8")

    (root / "empty").mkdir()
    return root


def test_serves_files_index_and_clean_urls(site_root: Path) -> None:
    handler = partial(_StaticHandler, directory=site_root, fallback=None)
    with _serve(handler) as client:
        status, body, _ = client.request("GET", "/")
        assert status == HTTPStatus.OK
        assert body == b"<h1>Home</h1>"

        status, body, headers = client.request("HEAD", "/")
        assert status == HTTPStatus.OK
        assert body == b""
        assert headers["content-length"] == str(len(b"<h1>Home</h1>"))

        status, body, _ = client.request("GET", "/about")
        assert status == HTTPStatus.OK
        assert body == b"<h1>About</h1>"

        status, body, _ = client.request("HEAD", "/about")
        assert status == HTTPStatus.OK
        assert body == b""

        status, _, headers = client.request("GET", "/docs?page=2")
        assert status == HTTPStatus.MOVED_PERMANENTLY
        assert headers["location"] == "/docs/?page=2"

        status, body, _ = client.request("GET", "/docs/")
        assert status == HTTPStatus.OK
        assert body == b"<h1>Docs</h1>"

        status, body, _ = client.request("GET", "/empty/")
        assert status == HTTPStatus.NOT_FOUND
        assert body == b"<h1>Custom 404</h1>"


def test_fallback_does_not_shadow_clean_urls_and_handles_leading_slash(
    site_root: Path,
) -> None:
    handler = partial(_StaticHandler, directory=site_root, fallback="/index.html")
    with _serve(handler) as client:
        status, body, _ = client.request("GET", "/about")
        assert status == HTTPStatus.OK
        assert body == b"<h1>About</h1>"

        status, body, _ = client.request("GET", "/spa/route/123")
        assert status == HTTPStatus.OK
        assert body == b"<h1>Home</h1>"

        status, body, _ = client.request("HEAD", "/spa/route/123")
        assert status == HTTPStatus.OK
        assert body == b""

        status, body, _ = client.request("GET", "/missing.js")
        assert status == HTTPStatus.NOT_FOUND
        assert body == b"<h1>Custom 404</h1>"


@pytest.mark.parametrize(
    "attack",
    [
        "/../secret",
        "/../secret.html",
        "/%2e%2e/secret",
        "/%2e%2e/secret.html",
        "/..%5csecret",
        "/C:/Windows/win.ini",
    ],
)
def test_blocks_path_traversal(site_root: Path, attack: str) -> None:
    handler = partial(_StaticHandler, directory=site_root, fallback="index.html")
    with _serve(handler) as client:
        status, body, _ = client.request("GET", attack)
        assert b"TOP SECRET" not in body
        assert status == HTTPStatus.NOT_FOUND


def test_dot_segment_resolves_safely(site_root: Path) -> None:
    handler = partial(_StaticHandler, directory=site_root, fallback="index.html")
    with _serve(handler) as client:
        status, body, _ = client.request("GET", "/.")
        assert b"TOP SECRET" not in body
        assert status in {HTTPStatus.OK, HTTPStatus.MOVED_PERMANENTLY}


@pytest.mark.parametrize("bad_fallback", ["../secret.html", "", "/"])
def test_fallback_validation_rejects_invalid_paths(
    site_root: Path, bad_fallback: str
) -> None:
    with pytest.raises(ValueError, match="fallback"):
        _resolve_fallback_path(site_root, bad_fallback)


def test_fallback_validation_accepts_leading_slash(site_root: Path) -> None:
    assert (
        _resolve_fallback_path(site_root, "/index.html")
        == (site_root / "index.html").resolve()
    )


@pytest.mark.parametrize("target", ["/", "/index.html", "/?tab=1", "/index.html?x=2"])
def test_html_handler_serves_root_and_index_with_query_and_head(target: str) -> None:
    payload = b"<p>Hello</p>"
    handler = _create_html_handler("<p>Hello</p>")
    with _serve(handler) as client:
        status, body, _ = client.request("GET", target)
        assert status == HTTPStatus.OK
        assert body == payload

        status, body, headers = client.request("HEAD", target)
        assert status == HTTPStatus.OK
        assert body == b""
        assert headers["content-length"] == str(len(payload))


def test_html_handler_returns_404_for_other_paths() -> None:
    handler = _create_html_handler("<p>Hello</p>")
    with _serve(handler) as client:
        status, _, _ = client.request("GET", "/other")
        assert status == HTTPStatus.NOT_FOUND
