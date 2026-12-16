import json
import os
import subprocess
import sys
import threading
from os import PathLike
from typing import Literal, TypedDict

from monoview._monoview import show_url as _show_native
from monoview._monoview import validate as _validate_native

DownloadConflict = Literal["rename", "overwrite"]
ExternalLinks = Literal["open", "allow", "deny"]

INTERRUPT_EXIT_CODE = 130
_SHUTDOWN_TIMEOUT_SECONDS = 2.0


class _NativeOptions(TypedDict):
    title: str
    width: int
    height: int
    min_size: tuple[int | None, int | None] | None
    max_size: tuple[int | None, int | None] | None
    download_dir: str | PathLike[str] | None
    download_conflict: DownloadConflict
    data_dir: str | PathLike[str] | None
    external_links: ExternalLinks


class Options(TypedDict, total=False):
    """Keyword options shared by ``show_url``, ``show_html``, and ``show_path``.

    Attributes
    ----------
    title : str, optional
        Window title displayed in the title bar. Defaults to ``"monoview"``.
    width : int, optional
        Initial logical window width in pixels (must be positive). Defaults to ``800``.
    height : int, optional
        Initial logical window height in pixels (must be positive). Defaults to ``600``.
    min_size : tuple[int | None, int | None] | None, optional
        Minimum logical ``(width, height)`` constraints. Either element may be ``None``
        to leave that axis unconstrained.
    max_size : tuple[int | None, int | None] | None, optional
        Maximum logical ``(width, height)`` constraints. Either element may be ``None``
        to leave that axis unconstrained.
    download_dir : str | os.PathLike[str] | None, optional
        Directory where browser downloads are saved. Defaults to the OS downloads
        directory.
    download_conflict : {"rename", "overwrite"}, optional
        Policy when a downloaded filename already exists. ``"overwrite"`` replaces the
        existing file and ``"rename"`` auto-numbers the new file (for example,
        ``chart (1).png``). Defaults to ``"overwrite"``.
    data_dir : str | os.PathLike[str] | None, optional
        Directory for persistent WebView profile and cache data. If ``None``, an
        isolated temporary directory is created and removed on exit.
    external_links : {"open", "allow", "deny"}, optional
        Policy for navigating outside the initial URL origin. ``"open"`` opens external
        links in the system browser, ``"allow"`` navigates inside the WebView, and
        ``"deny"`` blocks external navigation. Defaults to ``"open"``.
    in_process : bool, optional
        If ``True``, run the native event loop directly in the current process instead
        of spawning a worker subprocess. Requires the main thread and can only be run
        once per process. Defaults to ``False``.
    """

    title: str
    width: int
    height: int
    min_size: tuple[int | None, int | None] | None
    max_size: tuple[int | None, int | None] | None
    download_dir: str | PathLike[str] | None
    download_conflict: DownloadConflict
    data_dir: str | PathLike[str] | None
    external_links: ExternalLinks
    in_process: bool


def _to_path_str(value: str | PathLike[str] | None) -> str | None:
    if value is None:
        return None
    return os.fspath(value)


def _serialize_payload(url: str, native_options: _NativeOptions) -> str:
    min_size = native_options["min_size"]
    max_size = native_options["max_size"]
    payload: dict[str, object] = {
        "url": url,
        "title": native_options["title"],
        "width": native_options["width"],
        "height": native_options["height"],
        "min_size": list(min_size) if min_size is not None else None,
        "max_size": list(max_size) if max_size is not None else None,
        "download_dir": _to_path_str(native_options["download_dir"]),
        "download_conflict": native_options["download_conflict"],
        "data_dir": _to_path_str(native_options["data_dir"]),
        "external_links": native_options["external_links"],
    }
    return json.dumps(payload)


def _terminate_process(proc: subprocess.Popen[str]) -> None:
    try:
        proc.wait(timeout=_SHUTDOWN_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=_SHUTDOWN_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _show_subprocess(serialized: str) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-m", "monoview._worker"],
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )

    try:
        _, stderr = proc.communicate(serialized)
    except KeyboardInterrupt:
        _terminate_process(proc)
        raise

    if proc.returncode == INTERRUPT_EXIT_CODE:
        raise KeyboardInterrupt

    if proc.returncode != 0:
        detail = stderr.strip() or f"monoview worker exited with code {proc.returncode}"
        raise RuntimeError(detail)


def show_url(  # noqa: PLR0913
    url: str,
    *,
    title: str = "monoview",
    width: int = 800,
    height: int = 600,
    min_size: tuple[int | None, int | None] | None = None,
    max_size: tuple[int | None, int | None] | None = None,
    download_dir: str | PathLike[str] | None = None,
    download_conflict: DownloadConflict = "overwrite",
    data_dir: str | PathLike[str] | None = None,
    external_links: ExternalLinks = "open",
    in_process: bool = False,
) -> None:
    """Display an HTTP or HTTPS URL in a native single-window WebView.

    Blocks until the window is closed or interrupted with ``Ctrl+C``.

    Parameters
    ----------
    url : str
        Target ``http://`` or ``https://`` URL to load.
    title : str, default="monoview"
        Window title displayed in the title bar.
    width : int, default=800
        Initial logical window width in pixels. Must be greater than ``0``.
    height : int, default=600
        Initial logical window height in pixels. Must be greater than ``0``.
    min_size : tuple[int | None, int | None] | None, default=None
        Minimum logical ``(width, height)`` constraints. Each non-``None`` value must
        be greater than ``0`` and not exceed the corresponding ``max_size`` value.
    max_size : tuple[int | None, int | None] | None, default=None
        Maximum logical ``(width, height)`` constraints. Each non-``None`` value must
        be greater than ``0``.
    download_dir : str | os.PathLike[str] | None, default=None
        Destination directory for downloads. If ``None``, defaults to the OS downloads
        directory (falling back to the system temporary directory).
    download_conflict : {"rename", "overwrite"}, default="overwrite"
        Handling policy when a downloaded filename already exists in ``download_dir``:

        - ``"overwrite"``: replace the existing file.
        - ``"rename"``: append a numeric suffix (for example, ``chart (1).png``) to
          avoid overwriting.
    data_dir : str | os.PathLike[str] | None, default=None
        WebView user-data directory for cookies, storage, and cache. If ``None``, an
        ephemeral directory is created and deleted when the window closes.
    external_links : {"open", "allow", "deny"}, default="open"
        Handling policy for navigations outside the origin of ``url``:

        - ``"open"``: open external links and new-window requests in the default system
          browser.
        - ``"allow"``: allow external ``http``/``https`` navigations inside the WebView
          (new-window requests still open in the system browser).
        - ``"deny"``: block external navigations and new-window requests.
    in_process : bool, default=False
        If ``False``, runs the WebView in a dedicated worker subprocess so
        ``show_url`` can be called multiple times or from background threads. If
        ``True``, runs directly in the current process (must be on the main thread and
        at most once per process).

    Raises
    ------
    ValueError
        If ``url``, window dimensions, size constraints, ``download_conflict``, or
        ``external_links`` are invalid.
    RuntimeError
        If ``in_process=True`` is called outside the main thread, called more than once
        in the same process, or if window/WebView creation fails.
    KeyboardInterrupt
        If interrupted by ``SIGINT`` / ``Ctrl+C``.
    """
    native_options: _NativeOptions = {
        "title": title,
        "width": width,
        "height": height,
        "min_size": min_size,
        "max_size": max_size,
        "download_dir": download_dir,
        "download_conflict": download_conflict,
        "data_dir": data_dir,
        "external_links": external_links,
    }
    _validate_native(url, **native_options)

    if in_process:
        if threading.current_thread() is not threading.main_thread():
            msg = (
                "in_process=True must be called from the main thread; "
                "use in_process=False to run from a background thread"
            )
            raise RuntimeError(msg)

        _show_native(url, **native_options)
        return

    _show_subprocess(_serialize_payload(url, native_options))
