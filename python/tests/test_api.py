import json
import threading
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

import monoview
from monoview._monoview import validate


def test_version_exposed() -> None:
    assert isinstance(monoview.__version__, str)
    assert monoview.__version__


@pytest.mark.parametrize(
    "bad_url",
    [
        "not-a-url",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "ftp://example.com",
        "http://",
    ],
)
def test_validate_rejects_invalid_urls(bad_url: str) -> None:
    with pytest.raises(ValueError, match="url"):
        validate(bad_url)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"width": 0},
        {"height": 0},
        {"width": -10},
        {"min_size": (0, None)},
        {"max_size": (None, 0)},
        {"min_size": (500, None), "max_size": (400, None)},
        {"min_size": (None, 500), "max_size": (None, 400)},
    ],
)
def test_validate_rejects_invalid_dimensions(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"must be positive|cannot be greater"):
        validate("http://127.0.0.1:8000", **kwargs)


def test_validate_rejects_invalid_external_links() -> None:
    with pytest.raises(ValueError, match="external_links"):
        validate("http://127.0.0.1:8000", external_links=cast("Any", "invalid"))


def test_validate_rejects_invalid_download_conflict() -> None:
    with pytest.raises(ValueError, match="download_conflict"):
        validate("http://127.0.0.1:8000", download_conflict=cast("Any", "invalid"))


def test_validate_accepts_valid_options() -> None:
    validate(
        "https://example.com",
        title="Test",
        width=1024,
        height=768,
        min_size=(320, 240),
        max_size=(1920, 1080),
        download_dir=None,
        download_conflict="rename",
        data_dir=None,
        external_links="deny",
    )


def test_in_process_from_background_thread_raises() -> None:
    captured: list[BaseException] = []

    def worker() -> None:
        try:
            monoview.show_url("http://127.0.0.1:8000", in_process=True)
        except BaseException as exc:  # noqa: BLE001
            captured.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=5)

    assert len(captured) == 1
    assert isinstance(captured[0], RuntimeError)


def test_subprocess_show_url_passes_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.communicate.return_value = ("", "")
    popen_mock = MagicMock(return_value=fake_proc)
    monkeypatch.setattr("monoview._runner.subprocess.Popen", popen_mock)

    monoview.show_url(
        "http://127.0.0.1:8000",
        title="Demo",
        width=640,
        height=480,
        min_size=(320, None),
        download_conflict="rename",
        external_links="allow",
    )

    popen_mock.assert_called_once()
    sent = json.loads(fake_proc.communicate.call_args.args[0])
    assert sent["url"] == "http://127.0.0.1:8000"
    assert sent["title"] == "Demo"
    assert sent["min_size"] == [320, None]
    assert sent["download_conflict"] == "rename"
    assert sent["external_links"] == "allow"


def test_subprocess_show_url_propagates_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_proc = MagicMock()
    fake_proc.returncode = 1
    fake_proc.communicate.return_value = ("", "boom\n")
    monkeypatch.setattr(
        "monoview._runner.subprocess.Popen", MagicMock(return_value=fake_proc)
    )

    with pytest.raises(RuntimeError, match="boom"):
        monoview.show_url("http://127.0.0.1:8000")


def test_subprocess_show_url_propagates_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_proc = MagicMock()
    fake_proc.returncode = 130
    fake_proc.communicate.return_value = ("", "")
    monkeypatch.setattr(
        "monoview._runner.subprocess.Popen", MagicMock(return_value=fake_proc)
    )

    with pytest.raises(KeyboardInterrupt):
        monoview.show_url("http://127.0.0.1:8000")


def test_show_path_validates_existence_and_fallback(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        monoview.show_path(tmp_path / "does-not-exist.html")

    with pytest.raises(ValueError, match="fallback"):
        monoview.show_path(tmp_path, fallback="../escape.html")
