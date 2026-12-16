use std::{
    ffi::{OsStr, OsString},
    fs::DirBuilder,
    path::{Path, PathBuf},
    sync::atomic::{AtomicBool, AtomicU64, Ordering},
    thread,
    time::Duration,
};

use tao::{
    dpi::LogicalSize,
    event::{Event, WindowEvent},
    event_loop::{ControlFlow, EventLoopBuilder},
    platform::run_return::EventLoopExtRunReturn,
    window::{Window, WindowBuilder, WindowSizeConstraints},
};
use url::{Origin, Url};
use wry::{NewWindowResponse, WebContext, WebView, WebViewBuilder};

use crate::signal::{self, UserEvent};

static EVENT_LOOP_USED: AtomicBool = AtomicBool::new(false);
static TEMP_DIR_COUNTER: AtomicU64 = AtomicU64::new(0);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExternalLinks {
    Open,
    Allow,
    Deny,
}

impl ExternalLinks {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "open" => Ok(Self::Open),
            "allow" => Ok(Self::Allow),
            "deny" => Ok(Self::Deny),
            other => Err(format!(
                "external_links must be one of 'open', 'allow', or 'deny', got {other:?}"
            )),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DownloadConflict {
    Rename,
    Overwrite,
}

impl DownloadConflict {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "rename" => Ok(Self::Rename),
            "overwrite" => Ok(Self::Overwrite),
            other => Err(format!(
                "download_conflict must be one of 'rename' or 'overwrite', got {other:?}"
            )),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NavigationDecision {
    Allow,
    OpenExternal,
    Deny,
}

pub struct Config {
    pub url: Url,
    pub title: String,
    pub size: LogicalSize<f64>,
    pub constraints: WindowSizeConstraints,
    pub download_dir: PathBuf,
    pub download_conflict: DownloadConflict,
    pub data_dir: Option<PathBuf>,
    pub external_links: ExternalLinks,
}

pub fn parse_http_url(raw: &str) -> Result<Url, String> {
    let parsed = Url::parse(raw).map_err(|error| format!("invalid url {raw:?}: {error}"))?;

    if !matches!(parsed.scheme(), "http" | "https") || !parsed.has_host() {
        return Err(format!(
            "url must use http or https with a valid host, got {raw:?}"
        ));
    }

    Ok(parsed)
}

pub fn decide_navigation(
    target_url: &str,
    initial_origin: &Origin,
    policy: ExternalLinks,
) -> NavigationDecision {
    if target_url == "about:blank" {
        return NavigationDecision::Allow;
    }

    let Ok(parsed) = Url::parse(target_url) else {
        return NavigationDecision::Deny;
    };

    if parsed.scheme() == "blob" {
        return NavigationDecision::Allow;
    }

    if !matches!(parsed.scheme(), "http" | "https") || !parsed.has_host() {
        return NavigationDecision::Deny;
    }

    if parsed.origin() == *initial_origin {
        return NavigationDecision::Allow;
    }

    match policy {
        ExternalLinks::Allow => NavigationDecision::Allow,
        ExternalLinks::Open => NavigationDecision::OpenExternal,
        ExternalLinks::Deny => NavigationDecision::Deny,
    }
}

pub fn should_open_new_window(target_url: &str, policy: ExternalLinks) -> bool {
    if policy == ExternalLinks::Deny {
        return false;
    }

    parse_http_url(target_url).is_ok()
}

pub fn sanitize_filename(dest: &Path) -> OsString {
    match dest.file_name() {
        Some(name) if !name.is_empty() && name != "." && name != ".." => name.to_os_string(),
        _ => OsString::from("download"),
    }
}

pub fn unique_download_path(dir: &Path, filename: &OsStr) -> PathBuf {
    let candidate = dir.join(filename);
    if !candidate.exists() {
        return candidate;
    }

    let file_path = Path::new(filename);
    let stem = file_path
        .file_stem()
        .map(|s| s.to_string_lossy().into_owned())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "download".to_string());
    let ext = file_path
        .extension()
        .map(|e| e.to_string_lossy().into_owned());

    for index in 1u64..=10_000 {
        let next_name = match &ext {
            Some(ext) if !ext.is_empty() => format!("{stem} ({index}).{ext}"),
            _ => format!("{stem} ({index})"),
        };
        let next_path = dir.join(next_name);
        if !next_path.exists() {
            return next_path;
        }
    }

    dir.join(format!("{stem} ({}).tmp", std::process::id()))
}

pub fn resolve_download_path(dir: &Path, dest: &Path, conflict: DownloadConflict) -> PathBuf {
    let filename = sanitize_filename(dest);
    match conflict {
        DownloadConflict::Overwrite => dir.join(filename),
        DownloadConflict::Rename => unique_download_path(dir, &filename),
    }
}

struct TempDataDir {
    path: PathBuf,
}

impl TempDataDir {
    fn create() -> Result<Self, String> {
        let base = std::env::temp_dir();
        let pid = std::process::id();

        for _ in 0..100 {
            let seq = TEMP_DIR_COUNTER.fetch_add(1, Ordering::Relaxed);
            let candidate = base.join(format!("monoview-{pid}-{seq}"));

            #[cfg_attr(not(unix), allow(unused_mut))]
            let mut builder = DirBuilder::new();
            #[cfg(unix)]
            {
                use std::os::unix::fs::DirBuilderExt;
                builder.mode(0o700);
            }

            match builder.create(&candidate) {
                Ok(()) => return Ok(Self { path: candidate }),
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(error) => {
                    return Err(format!(
                        "failed to create temporary data directory {}: {error}",
                        candidate.display()
                    ));
                }
            }
        }

        Err("failed to allocate unique temporary data directory".to_string())
    }

    fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for TempDataDir {
    fn drop(&mut self) {
        // WebView2 on Windows may briefly keep files locked while shutting down.
        for attempt in 0..5 {
            match std::fs::remove_dir_all(&self.path) {
                Ok(()) => return,
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => return,
                Err(_) if attempt < 4 => thread::sleep(Duration::from_millis(50)),
                Err(_) => return,
            }
        }
    }
}

#[cfg(target_os = "linux")]
fn build_platform_webview(builder: WebViewBuilder<'_>, window: &Window) -> Result<WebView, String> {
    use tao::platform::unix::WindowExtUnix;
    use wry::WebViewBuilderExtUnix;

    let vbox = window
        .default_vbox()
        .ok_or_else(|| "failed to get default GTK container".to_string())?;
    builder
        .build_gtk(vbox)
        .map_err(|error| format!("failed to build webview: {error}"))
}

#[cfg(any(target_os = "windows", target_os = "macos"))]
fn build_platform_webview(builder: WebViewBuilder<'_>, window: &Window) -> Result<WebView, String> {
    builder
        .build(window)
        .map_err(|error| format!("failed to build webview: {error}"))
}

fn build_webview(
    window: &Window,
    context: &mut WebContext,
    url: &Url,
    external_links: ExternalLinks,
    download_dir: PathBuf,
    download_conflict: DownloadConflict,
) -> Result<WebView, String> {
    let initial_origin = url.origin();
    let builder = WebViewBuilder::new_with_web_context(context)
        .with_url(url.as_str())
        .with_navigation_handler(move |target_url| {
            match decide_navigation(&target_url, &initial_origin, external_links) {
                NavigationDecision::Allow => true,
                NavigationDecision::OpenExternal => {
                    let _ = open::that_detached(&target_url);
                    false
                }
                NavigationDecision::Deny => false,
            }
        })
        .with_new_window_req_handler(move |target_url, _| {
            if should_open_new_window(&target_url, external_links) {
                let _ = open::that_detached(&target_url);
            }

            NewWindowResponse::Deny
        })
        .with_download_started_handler(move |_, dest| {
            if std::fs::create_dir_all(&download_dir).is_err() {
                return false;
            }

            *dest = resolve_download_path(&download_dir, dest, download_conflict);
            true
        });

    build_platform_webview(builder, window)
}

pub fn show(config: Config) -> Result<bool, String> {
    if EVENT_LOOP_USED.swap(true, Ordering::SeqCst) {
        return Err(
            "in-process event loop can only be used once per process; use in_process=False to show multiple windows"
                .to_string(),
        );
    }

    let temp_data_dir = match &config.data_dir {
        Some(_) => None,
        None => Some(TempDataDir::create()?),
    };
    let effective_data_dir = config
        .data_dir
        .unwrap_or_else(|| temp_data_dir.as_ref().unwrap().path().to_path_buf());

    let mut event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let _signal_guard = signal::install(event_loop.create_proxy());

    let window = WindowBuilder::new()
        .with_title(config.title)
        .with_inner_size(config.size)
        .with_inner_size_constraints(config.constraints)
        .build(&event_loop)
        .map_err(|error| format!("failed to create window: {error}"))?;

    let mut context = WebContext::new(Some(effective_data_dir));
    let webview = build_webview(
        &window,
        &mut context,
        &config.url,
        config.external_links,
        config.download_dir,
        config.download_conflict,
    )?;

    let mut interrupted = false;

    event_loop.run_return(|event, _, control_flow| {
        *control_flow = ControlFlow::Wait;

        match event {
            Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                ..
            } => {
                *control_flow = ControlFlow::Exit;
            }
            Event::UserEvent(UserEvent::Interrupt) => {
                interrupted = true;
                *control_flow = ControlFlow::Exit;
            }
            _ => {}
        }
    });

    drop(webview);
    drop(context);
    drop(window);
    drop(_signal_guard);
    drop(event_loop);
    drop(temp_data_dir);

    Ok(interrupted)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_http_url_accepts_valid_http_and_https() {
        assert!(parse_http_url("http://127.0.0.1:8080/index.html?a=1").is_ok());
        assert!(parse_http_url("https://example.com/path").is_ok());
    }

    #[test]
    fn parse_http_url_rejects_invalid_and_non_http_urls() {
        assert!(parse_http_url("not-a-url").is_err());
        assert!(parse_http_url("file:///etc/passwd").is_err());
        assert!(parse_http_url("javascript:alert(1)").is_err());
        assert!(parse_http_url("ftp://example.com").is_err());
        assert!(parse_http_url("http://").is_err());
    }

    #[test]
    fn external_links_parse_variants() {
        assert_eq!(ExternalLinks::parse("open"), Ok(ExternalLinks::Open));
        assert_eq!(ExternalLinks::parse("allow"), Ok(ExternalLinks::Allow));
        assert_eq!(ExternalLinks::parse("deny"), Ok(ExternalLinks::Deny));
        assert!(ExternalLinks::parse("invalid").is_err());
    }

    #[test]
    fn decide_navigation_respects_origin_and_policy() {
        let origin = parse_http_url("http://127.0.0.1:8080/app")
            .unwrap()
            .origin();

        assert_eq!(
            decide_navigation("http://127.0.0.1:8080/other", &origin, ExternalLinks::Deny),
            NavigationDecision::Allow
        );
        assert_eq!(
            decide_navigation("about:blank", &origin, ExternalLinks::Deny),
            NavigationDecision::Allow
        );
        assert_eq!(
            decide_navigation(
                "blob:http://127.0.0.1:8080/abc",
                &origin,
                ExternalLinks::Deny
            ),
            NavigationDecision::Allow
        );
        assert_eq!(
            decide_navigation("https://example.com", &origin, ExternalLinks::Open),
            NavigationDecision::OpenExternal
        );
        assert_eq!(
            decide_navigation("https://example.com", &origin, ExternalLinks::Allow),
            NavigationDecision::Allow
        );
        assert_eq!(
            decide_navigation("https://example.com", &origin, ExternalLinks::Deny),
            NavigationDecision::Deny
        );
        assert_eq!(
            decide_navigation("http://127.0.0.1:9999/", &origin, ExternalLinks::Open),
            NavigationDecision::OpenExternal
        );
        assert_eq!(
            decide_navigation("file:///etc/passwd", &origin, ExternalLinks::Allow),
            NavigationDecision::Deny
        );
        assert_eq!(
            decide_navigation("javascript:alert(1)", &origin, ExternalLinks::Allow),
            NavigationDecision::Deny
        );
    }

    #[test]
    fn should_open_new_window_checks_policy_and_scheme() {
        assert!(should_open_new_window(
            "https://example.com",
            ExternalLinks::Open
        ));
        assert!(should_open_new_window(
            "http://example.com",
            ExternalLinks::Allow
        ));
        assert!(!should_open_new_window(
            "https://example.com",
            ExternalLinks::Deny
        ));
        assert!(!should_open_new_window(
            "file:///tmp/a",
            ExternalLinks::Open
        ));
    }

    #[test]
    fn sanitize_filename_handles_edge_cases() {
        assert_eq!(
            sanitize_filename(Path::new("/a/b/report.csv")),
            "report.csv"
        );
        assert_eq!(sanitize_filename(Path::new("..")), "download");
        assert_eq!(sanitize_filename(Path::new(".")), "download");
        assert_eq!(sanitize_filename(Path::new("")), "download");
    }

    #[test]
    fn unique_download_path_avoids_overwriting() {
        let dir = TempDataDir::create().unwrap();
        let first = unique_download_path(dir.path(), OsStr::new("report.csv"));
        assert_eq!(first, dir.path().join("report.csv"));

        std::fs::write(&first, b"1").unwrap();
        let second = unique_download_path(dir.path(), OsStr::new("report.csv"));
        assert_eq!(second, dir.path().join("report (1).csv"));

        std::fs::write(&second, b"2").unwrap();
        let third = unique_download_path(dir.path(), OsStr::new("report.csv"));
        assert_eq!(third, dir.path().join("report (2).csv"));

        let no_ext = dir.path().join("download");
        std::fs::write(&no_ext, b"0").unwrap();
        let next_no_ext = unique_download_path(dir.path(), OsStr::new("download"));
        assert_eq!(next_no_ext, dir.path().join("download (1)"));
    }

    #[test]
    fn download_conflict_parse_variants() {
        assert_eq!(
            DownloadConflict::parse("rename"),
            Ok(DownloadConflict::Rename)
        );
        assert_eq!(
            DownloadConflict::parse("overwrite"),
            Ok(DownloadConflict::Overwrite)
        );
        assert!(DownloadConflict::parse("invalid").is_err());
    }

    #[test]
    fn resolve_download_path_respects_conflict_policy() {
        let dir = TempDataDir::create().unwrap();
        let existing = dir.path().join("chart.png");
        std::fs::write(&existing, b"old").unwrap();

        let overwrite_path = resolve_download_path(
            dir.path(),
            Path::new("chart.png"),
            DownloadConflict::Overwrite,
        );
        assert_eq!(overwrite_path, existing);

        let rename_path =
            resolve_download_path(dir.path(), Path::new("chart.png"), DownloadConflict::Rename);
        assert_eq!(rename_path, dir.path().join("chart (1).png"));
    }

    #[test]
    fn temp_data_dir_is_created_and_cleaned_up() {
        let path = {
            let temp = TempDataDir::create().unwrap();
            assert!(temp.path().is_dir());
            temp.path().to_path_buf()
        };
        assert!(!path.exists());
    }
}
