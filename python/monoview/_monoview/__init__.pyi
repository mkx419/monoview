from os import PathLike
from typing import Literal, TypeAlias

__all__ = ["__version__", "show_url", "validate"]

__version__: str

DownloadConflict: TypeAlias = Literal["rename", "overwrite"]
ExternalLinks: TypeAlias = Literal["open", "allow", "deny"]

def validate(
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
) -> None: ...
def show_url(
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
) -> None: ...
