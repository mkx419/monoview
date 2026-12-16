# MonoView

Simple single-window WebView viewer for Python powered by [wry](https://github.com/tauri-apps/wry) and [tao](https://github.com/tauri-apps/tao).

## Requirements

- Python 3.11+
- **Windows**: Microsoft Edge WebView2 Runtime (pre-installed on Windows 10/11)
- **macOS**: Built-in WebKit (`WKWebView`)
- **Linux**: GTK 3 and WebKit2GTK (`libwebkit2gtk-4.1-dev`, `libgtk-3-dev`)

## Usage

### Show an HTML string (e.g., Altair charts)

```python
import monoview

monoview.show_html("<h1>Hello, MonoView!</h1>", title="Hello")

# Example with Altair:
# monoview.show_html(chart.to_html(), title="Sales")
```

### Show a local file or static directory

```python
import monoview

# Serve a static site directory (supports index.html, clean URLs, and 404.html)
monoview.show_path("./dist", fallback="index.html", title="My App")

# Serve a single HTML file (its parent directory is used as the HTTP root)
monoview.show_path("./report.html")
```

> **Note:** When passing a single file to `show_path`, MonoView serves its parent directory over `127.0.0.1` so relative CSS/JS/image assets load normally. Avoid pointing `show_path` at a file inside a directory containing sensitive files if the page runs untrusted scripts.

### Show a URL

```python
import monoview

monoview.show_url("http://127.0.0.1:8000", title="Local App", width=1024, height=768)
```

## Options

All entry points (`show_url`, `show_html`, `show_path`) accept the following keyword options:

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `title` | `str` | `"monoview"` | Window title |
| `width` | `int` | `800` | Initial logical width (`> 0`) |
| `height` | `int` | `600` | Initial logical height (`> 0`) |
| `min_size` | `tuple[int \| None, int \| None] \| None` | `None` | Minimum logical `(width, height)` |
| `max_size` | `tuple[int \| None, int \| None] \| None` | `None` | Maximum logical `(width, height)` |
| `download_dir` | `str \| PathLike[str] \| None` | OS Downloads dir | Download destination directory |
| `download_conflict` | `"rename" \| "overwrite"` | `"overwrite"` | Policy when a downloaded filename already exists (`"overwrite"`: replace existing file, `"rename"`: auto-number as `name (1).ext`) |
| `data_dir` | `str \| PathLike[str] \| None` | Ephemeral temp dir | WebView profile/cache directory; if omitted, an isolated temporary directory is created and removed on exit |
| `external_links` | `"open" \| "allow" \| "deny"` | `"open"` | Policy for navigations outside the initial origin (`"open"`: open in system browser, `"allow"`: navigate in-window, `"deny"`: block) |
| `in_process` | `bool` | `False` | Run the WebView directly in the current process instead of a dedicated worker subprocess |

### Process & Threading Model

By default (`in_process=False`), MonoView launches the native WebView inside a short-lived worker subprocess (`python -m monoview._worker`). This avoids OS event-loop limitations (`tao` only allows one `EventLoop` per process on the main thread), enabling:

- Calling `show_url` / `show_html` / `show_path` multiple times in a single Python process (scripts, REPL, notebooks)
- Calling from background threads
- Clean WebView resource teardown on exit

If you need zero-subprocess execution (e.g., in frozen single-binary apps), pass `in_process=True`. In that mode, `show_url` must be called on the main thread and at most once per process.

## Development

```bash
# Install dev dependencies (pytest) and build native extension
uv sync --group dev

# Run Rust tests and lints
cargo test
cargo clippy --all-targets

# Run Python lints, type checks, and tests
ruff check --no-fix
ty check
uv run pytest
```

## License

MIT
