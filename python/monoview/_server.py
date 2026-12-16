import mimetypes
import os
import shutil
import sys
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from os import PathLike
from pathlib import Path
from socket import socket
from socketserver import BaseServer
from threading import Thread
from typing import Any, Unpack
from urllib.parse import quote, unquote, urlsplit

from monoview._viewer import Options, show_url

if sys.version_info >= (3, 12):
    from typing import override
else:
    from typing_extensions import override

_INDEX_FILES = ("index.html", "index.htm")
_DEFAULT_CONTENT_TYPE = "application/octet-stream"


@dataclass(frozen=True, slots=True)
class _RouteResult:
    status: HTTPStatus
    file_path: Path | None = None
    redirect_location: str | None = None


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _QuietHTTPRequestHandler(BaseHTTPRequestHandler):
    @override
    def log_message(self, format: str, *args: Any) -> None:
        pass


def _guess_content_type(file_path: Path) -> str:
    content_type, _ = mimetypes.guess_type(str(file_path))
    return content_type or _DEFAULT_CONTENT_TYPE


def _resolve_relative_path(root: Path, raw_path: str) -> Path | None:
    cleaned = raw_path.replace("\\", "/")
    parts: list[str] = []

    for segment in cleaned.split("/"):
        if not segment or segment == ".":
            continue
        if segment == ".." or ":" in segment or "\x00" in segment:
            return None
        parts.append(segment)

    candidate = root.joinpath(*parts) if parts else root
    try:
        resolved = candidate.resolve()
    except OSError:
        return None

    if not resolved.is_relative_to(root):
        return None

    return resolved


def _resolve_fallback_path(root: Path, fallback: str | None) -> Path | None:
    if fallback is None:
        return None

    stripped = fallback.lstrip("/")
    if not stripped:
        msg = "fallback must be a non-empty relative path"
        raise ValueError(msg)

    resolved = _resolve_relative_path(root, stripped)
    if resolved is None or resolved == root:
        msg = f"fallback must resolve to a path within the root directory: {fallback!r}"
        raise ValueError(msg)

    return resolved


class _StaticHandler(_QuietHTTPRequestHandler):
    def __init__(
        self,
        request: socket | tuple[bytes, socket],
        client_address: Any,  # noqa: ANN401
        server: BaseServer,
        directory: str | PathLike[str],
        fallback: str | None = None,
    ) -> None:
        self._root = Path(directory).resolve()
        self._fallback_file = _resolve_fallback_path(self._root, fallback)
        super().__init__(request, client_address, server)

    def do_GET(self) -> None:
        self._serve(send_body=True)

    def do_HEAD(self) -> None:
        self._serve(send_body=False)

    def _resolve_directory_index(
        self, target: Path, raw_path: str, query: str
    ) -> _RouteResult | None:
        for index_name in _INDEX_FILES:
            index_file = target / index_name
            if index_file.is_file() and index_file.resolve().is_relative_to(self._root):
                if not raw_path.endswith("/"):
                    location = f"{raw_path}/?{query}" if query else f"{raw_path}/"
                    return _RouteResult(
                        status=HTTPStatus.MOVED_PERMANENTLY,
                        redirect_location=location,
                    )
                return _RouteResult(status=HTTPStatus.OK, file_path=index_file)
        return None

    def _resolve_clean_html(self, target: Path) -> Path | None:
        html_candidate = target.with_name(f"{target.name}.html")
        try:
            resolved_html = html_candidate.resolve()
        except OSError:
            return None

        if resolved_html.is_relative_to(self._root) and resolved_html.is_file():
            return resolved_html
        return None

    def _resolve_fallback_or_404(self, *, has_extension: bool) -> _RouteResult:
        if (
            self._fallback_file is not None
            and not has_extension
            and self._fallback_file.is_file()
        ):
            return _RouteResult(status=HTTPStatus.OK, file_path=self._fallback_file)

        not_found_path = self._root / "404.html"
        if not_found_path.is_file() and not_found_path.resolve().is_relative_to(
            self._root
        ):
            return _RouteResult(status=HTTPStatus.NOT_FOUND, file_path=not_found_path)

        return _RouteResult(status=HTTPStatus.NOT_FOUND)

    def _resolve_request(self) -> _RouteResult:
        parts = urlsplit(self.path)
        decoded_path = unquote(parts.path)
        has_extension = bool(Path(decoded_path).suffix)
        target = _resolve_relative_path(self._root, decoded_path)
        if target is None:
            return _RouteResult(status=HTTPStatus.NOT_FOUND)

        if target.is_file():
            return _RouteResult(status=HTTPStatus.OK, file_path=target)

        if target.is_dir():
            resolved_dir = self._resolve_directory_index(
                target, parts.path, parts.query
            )
            if resolved_dir is not None:
                return resolved_dir

        if (
            target != self._root
            and not has_extension
            and not decoded_path.endswith("/")
        ):
            resolved_html = self._resolve_clean_html(target)
            if resolved_html is not None:
                return _RouteResult(status=HTTPStatus.OK, file_path=resolved_html)

        return self._resolve_fallback_or_404(has_extension=has_extension)

    def _serve(self, *, send_body: bool) -> None:
        route = self._resolve_request()

        if route.redirect_location is not None:
            self.send_response(route.status)
            self.send_header("Location", route.redirect_location)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if route.file_path is None:
            self.send_error(route.status)
            return

        self._send_file(route.file_path, route.status, send_body=send_body)

    def _send_file(
        self, file_path: Path, status: HTTPStatus, *, send_body: bool
    ) -> None:
        try:
            with file_path.open("rb") as fh:
                size = os.fstat(fh.fileno()).st_size
                self.send_response(status)
                self.send_header("Content-Type", _guess_content_type(file_path))
                self.send_header("Content-Length", str(size))
                self.end_headers()

                if send_body:
                    shutil.copyfileobj(fh, self.wfile)
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND)


def _create_html_handler(html: str) -> type[BaseHTTPRequestHandler]:
    payload = html.encode("utf-8")

    class _HtmlHandler(_QuietHTTPRequestHandler):
        def _serve(self, *, send_body: bool) -> None:
            path = urlsplit(self.path).path
            if path not in ("/", "/index.html"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

            if send_body:
                self.wfile.write(payload)

        def do_GET(self) -> None:
            self._serve(send_body=True)

        def do_HEAD(self) -> None:
            self._serve(send_body=False)

    return _HtmlHandler


def _show_with_server(
    options: Options,
    handler: type[BaseHTTPRequestHandler] | partial[BaseHTTPRequestHandler],
    entry: str = "",
) -> None:
    server = _ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]

    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        show_url(f"http://127.0.0.1:{port}/{entry}", **options)
    finally:
        server.shutdown()
        server.server_close()


def show_html(html: str, **options: Unpack[Options]) -> None:
    """Display an in-memory HTML string in a native WebView window.

    Starts a temporary local HTTP server bound to ``127.0.0.1`` that serves ``html``
    at ``/`` and ``/index.html`` (with any query string), displays it in a WebView,
    and shuts the server down when the window closes.

    Parameters
    ----------
    html : str
        UTF-8 HTML document string to serve and display.
    **options : Unpack[Options]
        Additional window, WebView, and execution options forwarded to
        :func:`show_url`.

    Raises
    ------
    ValueError
        If any option in ``options`` is invalid.
    RuntimeError
        If launching the WebView fails or violates ``in_process=True`` constraints.
    KeyboardInterrupt
        If interrupted by ``SIGINT`` / ``Ctrl+C``.
    """
    _show_with_server(options, _create_html_handler(html))


def show_path(
    path: str | PathLike[str],
    *,
    fallback: str | None = None,
    **options: Unpack[Options],
) -> None:
    """Serve a local file or directory over HTTP and display it in a WebView window.

    Starts a temporary static HTTP server bound to ``127.0.0.1`` with directory
    listings disabled, automatic ``index.html`` / ``index.htm`` resolution, clean
    extensionless ``.html`` URL support, and custom ``404.html`` support.

    Parameters
    ----------
    path : str | os.PathLike[str]
        Path to an existing file or directory. When a file is given, its parent
        directory is used as the HTTP document root so relative assets load normally,
        and the WebView opens that file directly.
    fallback : str | None, default=None
        Optional relative path within the served root directory (for example,
        ``"index.html"``) returned with HTTP 200 for unmatched extensionless routes,
        enabling client-side SPA routing.
    **options : Unpack[Options]
        Additional window, WebView, and execution options forwarded to
        :func:`show_url`.

    Raises
    ------
    FileNotFoundError
        If ``path`` does not exist.
    ValueError
        If ``fallback`` is empty or resolves outside the served root directory, or if
        any option in ``options`` is invalid.
    RuntimeError
        If launching the WebView fails or violates ``in_process=True`` constraints.
    KeyboardInterrupt
        If interrupted by ``SIGINT`` / ``Ctrl+C``.

    Notes
    -----
    Because passing a single file serves its entire parent directory over
    ``127.0.0.1``, avoid pointing ``show_path`` at untrusted HTML located alongside
    sensitive files.
    """
    resolved = Path(path).resolve()

    if not resolved.exists():
        raise FileNotFoundError(resolved)

    if resolved.is_dir():
        root = resolved
        entry = ""
    else:
        root = resolved.parent
        entry = quote(resolved.name)

    _resolve_fallback_path(root, fallback)

    _show_with_server(
        options,
        partial(_StaticHandler, directory=root, fallback=fallback),
        entry=entry,
    )
