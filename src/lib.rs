#[cfg(not(any(target_os = "windows", target_os = "macos", target_os = "linux")))]
compile_error!("monoview only supports Windows, macOS, and Linux");

mod runner;
mod signal;

use pyo3::prelude::*;

/// Native PyO3 extension module backing `monoview`.
#[pymodule(name = "_monoview")]
mod monoview {
    use std::path::PathBuf;

    #[cfg(windows)]
    use pyo3::exceptions::PyKeyboardInterrupt;
    use pyo3::{
        exceptions::{PyRuntimeError, PyValueError},
        prelude::*,
    };
    use tao::{
        dpi::{LogicalSize, LogicalUnit, PixelUnit},
        window::WindowSizeConstraints,
    };

    use crate::runner::{Config, DownloadConflict, ExternalLinks, parse_http_url};

    #[pymodule_init]
    fn init(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add("__version__", env!("CARGO_PKG_VERSION"))
    }

    fn validate_positive(value: i64, name: &str) -> PyResult<u32> {
        if value <= 0 {
            return Err(PyValueError::new_err(format!(
                "{name} must be positive (> 0), got {value}"
            )));
        }

        u32::try_from(value)
            .map_err(|_| PyValueError::new_err(format!("{name} is too large, got {value}")))
    }

    fn validate_size_pair(
        pair: Option<(Option<i64>, Option<i64>)>,
        name: &str,
    ) -> PyResult<(Option<u32>, Option<u32>)> {
        let (width, height) = pair.unwrap_or((None, None));
        let width = width
            .map(|v| validate_positive(v, &format!("{name}[0]")))
            .transpose()?;
        let height = height
            .map(|v| validate_positive(v, &format!("{name}[1]")))
            .transpose()?;
        Ok((width, height))
    }

    fn validate_size_range(min: Option<u32>, max: Option<u32>, axis: usize) -> PyResult<()> {
        if let (Some(min_v), Some(max_v)) = (min, max)
            && min_v > max_v
        {
            return Err(PyValueError::new_err(format!(
                "min_size[{axis}] cannot be greater than max_size[{axis}]"
            )));
        }
        Ok(())
    }

    fn to_logical_unit(value: Option<u32>) -> Option<PixelUnit> {
        value.map(|v| PixelUnit::Logical(LogicalUnit::new(v as f64)))
    }

    #[allow(clippy::too_many_arguments)]
    fn build_config(
        url: &str,
        title: &str,
        width: i64,
        height: i64,
        min_size: Option<(Option<i64>, Option<i64>)>,
        max_size: Option<(Option<i64>, Option<i64>)>,
        download_dir: Option<PathBuf>,
        download_conflict: &str,
        data_dir: Option<PathBuf>,
        external_links: &str,
    ) -> PyResult<Config> {
        let parsed_url = parse_http_url(url).map_err(PyValueError::new_err)?;
        let external_links = ExternalLinks::parse(external_links).map_err(PyValueError::new_err)?;
        let download_conflict =
            DownloadConflict::parse(download_conflict).map_err(PyValueError::new_err)?;

        let size = LogicalSize::new(
            validate_positive(width, "width")? as f64,
            validate_positive(height, "height")? as f64,
        );

        let (min_width, min_height) = validate_size_pair(min_size, "min_size")?;
        let (max_width, max_height) = validate_size_pair(max_size, "max_size")?;
        validate_size_range(min_width, max_width, 0)?;
        validate_size_range(min_height, max_height, 1)?;

        let constraints = WindowSizeConstraints::new(
            to_logical_unit(min_width),
            to_logical_unit(min_height),
            to_logical_unit(max_width),
            to_logical_unit(max_height),
        );

        let download_dir = download_dir
            .or_else(dirs::download_dir)
            .unwrap_or_else(std::env::temp_dir);

        Ok(Config {
            url: parsed_url,
            title: title.to_string(),
            size,
            constraints,
            download_dir,
            download_conflict,
            data_dir,
            external_links,
        })
    }

    /// Validate arguments accepted by `show_url` without creating a window.
    ///
    /// Parameters
    /// ----------
    /// url : str
    ///     Target ``http://`` or ``https://`` URL.
    /// title : str, default="monoview"
    ///     Window title.
    /// width : int, default=800
    ///     Initial logical width in pixels (must be greater than ``0``).
    /// height : int, default=600
    ///     Initial logical height in pixels (must be greater than ``0``).
    /// min_size : tuple[int | None, int | None] | None, default=None
    ///     Minimum logical ``(width, height)`` constraints.
    /// max_size : tuple[int | None, int | None] | None, default=None
    ///     Maximum logical ``(width, height)`` constraints.
    /// download_dir : str | os.PathLike[str] | None, default=None
    ///     Download destination directory.
    /// download_conflict : {"rename", "overwrite"}, default="overwrite"
    ///     Conflict handling policy when a download filename already exists.
    /// data_dir : str | os.PathLike[str] | None, default=None
    ///     WebView profile/cache directory.
    /// external_links : {"open", "allow", "deny"}, default="open"
    ///     External navigation handling policy.
    ///
    /// Raises
    /// ------
    /// ValueError
    ///     If any argument is invalid.
    #[allow(clippy::too_many_arguments)]
    #[pyfunction(signature = (
        url,
        *,
        title = "monoview",
        width = 800,
        height = 600,
        min_size = None,
        max_size = None,
        download_dir = None,
        download_conflict = "overwrite",
        data_dir = None,
        external_links = "open",
    ))]
    fn validate(
        url: &str,
        title: &str,
        width: i64,
        height: i64,
        min_size: Option<(Option<i64>, Option<i64>)>,
        max_size: Option<(Option<i64>, Option<i64>)>,
        download_dir: Option<PathBuf>,
        download_conflict: &str,
        data_dir: Option<PathBuf>,
        external_links: &str,
    ) -> PyResult<()> {
        let _ = build_config(
            url,
            title,
            width,
            height,
            min_size,
            max_size,
            download_dir,
            download_conflict,
            data_dir,
            external_links,
        )?;
        Ok(())
    }

    /// Show a URL in the native WebView event loop in the current process.
    ///
    /// Must be called on the main thread and at most once per process. Most callers
    /// should prefer :func:`monoview.show_url`.
    ///
    /// Parameters
    /// ----------
    /// url : str
    ///     Target ``http://`` or ``https://`` URL.
    /// title : str, default="monoview"
    ///     Window title.
    /// width : int, default=800
    ///     Initial logical width in pixels (must be greater than ``0``).
    /// height : int, default=600
    ///     Initial logical height in pixels (must be greater than ``0``).
    /// min_size : tuple[int | None, int | None] | None, default=None
    ///     Minimum logical ``(width, height)`` constraints.
    /// max_size : tuple[int | None, int | None] | None, default=None
    ///     Maximum logical ``(width, height)`` constraints.
    /// download_dir : str | os.PathLike[str] | None, default=None
    ///     Download destination directory.
    /// download_conflict : {"rename", "overwrite"}, default="overwrite"
    ///     Conflict handling policy when a download filename already exists.
    /// data_dir : str | os.PathLike[str] | None, default=None
    ///     WebView profile/cache directory.
    /// external_links : {"open", "allow", "deny"}, default="open"
    ///     External navigation handling policy.
    ///
    /// Raises
    /// ------
    /// ValueError
    ///     If any argument is invalid.
    /// RuntimeError
    ///     If the event loop has already been used or WebView initialization fails.
    /// KeyboardInterrupt
    ///     If interrupted by ``SIGINT`` / ``Ctrl+C``.
    #[allow(clippy::too_many_arguments)]
    #[pyfunction(signature = (
        url,
        *,
        title = "monoview",
        width = 800,
        height = 600,
        min_size = None,
        max_size = None,
        download_dir = None,
        download_conflict = "overwrite",
        data_dir = None,
        external_links = "open",
    ))]
    fn show_url(
        py: Python<'_>,
        url: &str,
        title: &str,
        width: i64,
        height: i64,
        min_size: Option<(Option<i64>, Option<i64>)>,
        max_size: Option<(Option<i64>, Option<i64>)>,
        download_dir: Option<PathBuf>,
        download_conflict: &str,
        data_dir: Option<PathBuf>,
        external_links: &str,
    ) -> PyResult<()> {
        let config = build_config(
            url,
            title,
            width,
            height,
            min_size,
            max_size,
            download_dir,
            download_conflict,
            data_dir,
            external_links,
        )?;

        let interrupted = py
            .detach(|| crate::runner::show(config))
            .map_err(PyRuntimeError::new_err)?;

        if interrupted {
            py.check_signals()?;
            #[cfg(windows)]
            return Err(PyKeyboardInterrupt::new_err(()));
        }

        Ok(())
    }
}
