//! Service settings from `DOCPROC_*` environment variables.
//!
//! Errors name the variable, never its value. `Debug` redacts every secret.

use std::fmt;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::str::FromStr;
use std::time::Duration;

use docproc_core::ocr::options::parse_installed_languages;
use docproc_core::token::MIN_SECRET_LENGTH;
use docproc_core::Limits;
use docproc_storage::S3Config;
use docproc_telemetry::LogFormat;
use thiserror::Error;

use crate::replay::{DEFAULT_NONCE_CACHE_SIZE, MAX_NONCE_CACHE_SIZE};

/// A setting is missing or invalid.
#[derive(Clone, Debug, PartialEq, Eq, Error)]
pub enum ConfigError {
    /// A required variable is unset or empty.
    #[error("{0} is required")]
    Missing(&'static str),
    /// A variable does not parse or is out of range.
    #[error("{0} is invalid")]
    Invalid(&'static str),
}

/// Tesseract languages the image installs (`DOCPROC_OCR_LANGUAGES` default): the F232
/// mapping (`eng`, `deu`, `spa`, `fra`) plus the worker image's `ara` and `fas`.
pub const DEFAULT_OCR_LANGUAGES: &str = "eng,deu,spa,fra,ara,fas";

/// Most OCR recognition or PDF analysis threads accepted.
pub const MAX_OCR_THREADS: usize = 256;

/// Smallest worker memory limit: room for PDFium, Tesseract data, and one page.
pub const MIN_WORKER_MEMORY_BYTES: u64 = 256 * 1024 * 1024;

/// OCR settings (R15-04).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OcrConfig {
    /// `DOCPROC_PDFIUM_LIBRARY`: the PDFium shared library. Unset: OCR is off and `/v1/ocr`
    /// answers `not_implemented` (the backend falls back to Python).
    pub pdfium_library: Option<PathBuf>,
    /// `DOCPROC_TESSDATA_PREFIX`: traineddata directory; unset uses Tesseract's default.
    pub tessdata_prefix: Option<String>,
    /// `DOCPROC_OCR_LANGUAGES`: comma-separated Tesseract codes a request may use.
    pub languages: Vec<String>,
    /// `DOCPROC_OCR_THREADS`: recognition pool size; default the CPUs available to the
    /// process (the container's CPU quota on Linux).
    pub threads: usize,
}

fn default_threads() -> usize {
    std::thread::available_parallelism().map_or(1, usize::from)
}

/// Everything the service reads at start.
#[derive(Clone)]
pub struct Config {
    /// API listener (`DOCPROC_BIND_ADDR`, default `0.0.0.0:8091`).
    pub bind_addr: SocketAddr,
    /// Metrics listener (`DOCPROC_METRICS_BIND_ADDR`, default `0.0.0.0:9091`).
    pub metrics_bind_addr: SocketAddr,
    /// `DOCPROC_LOG_FORMAT`: `json` (default) or `text`.
    pub log_format: LogFormat,
    /// `DOCPROC_LOG_LEVEL`, an `EnvFilter` directive (default `info`).
    pub log_level: String,
    /// `DOCPROC_SHARED_SECRET`, then `DOCPROC_SHARED_SECRET_PREVIOUS` during rotation.
    pub secrets: Vec<Vec<u8>>,
    /// `DOCPROC_TOKEN_MAX_TTL_SECONDS` (default 300).
    pub token_max_ttl_seconds: u64,
    /// `DOCPROC_TOKEN_CLOCK_SKEW_SECONDS` (default 30).
    pub token_clock_skew_seconds: u64,
    /// `DOCPROC_NONCE_CACHE_SIZE`: most single-use nonces held (R15-07, default 100,000).
    pub nonce_cache_size: usize,
    /// Resource limits (`DOCPROC_MAX_*`, `DOCPROC_*_TIMEOUT_MS`).
    pub limits: Limits,
    /// Object storage (`DOCPROC_S3_*`).
    pub s3: S3Config,
    /// `DOCPROC_READY_TIMEOUT_MS`: budget of the `/ready` storage check (default 2000).
    pub ready_timeout: Duration,
    /// OCR (`DOCPROC_PDFIUM_LIBRARY`, `DOCPROC_OCR_*`, `DOCPROC_TESSDATA_PREFIX`).
    pub ocr: OcrConfig,
    /// `DOCPROC_EXTRACT_THREADS`: PDF page-analysis pool size (R15-05); default the CPUs
    /// available to the process. Extraction also needs `DOCPROC_PDFIUM_LIBRARY`.
    pub extract_threads: usize,
    /// `DOCPROC_ISOLATE_PDFIUM` (default `true`): run the PDFium part of each OCR and
    /// extraction job in a worker process that is killed when the request stops waiting.
    /// `false` runs it in process (development and tests).
    pub isolate_pdfium: bool,
    /// `DOCPROC_WORKER_MEMORY_BYTES`: resident memory above which a worker process is killed;
    /// default the job memory budget, at least [`MIN_WORKER_MEMORY_BYTES`].
    pub worker_memory_bytes: u64,
}

impl fmt::Debug for Config {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Config")
            .field("bind_addr", &self.bind_addr)
            .field("metrics_bind_addr", &self.metrics_bind_addr)
            .field("log_format", &self.log_format)
            .field("log_level", &self.log_level)
            .field("secrets", &format!("<{} redacted>", self.secrets.len()))
            .field("token_max_ttl_seconds", &self.token_max_ttl_seconds)
            .field("token_clock_skew_seconds", &self.token_clock_skew_seconds)
            .field("nonce_cache_size", &self.nonce_cache_size)
            .field("limits", &self.limits)
            .field("s3", &self.s3)
            .field("ready_timeout", &self.ready_timeout)
            .field("ocr", &self.ocr)
            .field("extract_threads", &self.extract_threads)
            .field("isolate_pdfium", &self.isolate_pdfium)
            .field("worker_memory_bytes", &self.worker_memory_bytes)
            .finish()
    }
}

struct Env<'a, F: Fn(&str) -> Option<String>> {
    lookup: &'a F,
}

impl<F: Fn(&str) -> Option<String>> Env<'_, F> {
    fn raw(&self, name: &'static str) -> Option<String> {
        (self.lookup)(name)
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty())
    }

    fn required(&self, name: &'static str) -> Result<String, ConfigError> {
        self.raw(name).ok_or(ConfigError::Missing(name))
    }

    fn parsed<T: FromStr>(&self, name: &'static str, default: T) -> Result<T, ConfigError> {
        match self.raw(name) {
            None => Ok(default),
            Some(value) => value.parse().map_err(|_| ConfigError::Invalid(name)),
        }
    }

    fn boolean(&self, name: &'static str, default: bool) -> Result<bool, ConfigError> {
        match self.raw(name).map(|value| value.to_ascii_lowercase()) {
            None => Ok(default),
            Some(value) if matches!(value.as_str(), "1" | "true" | "yes" | "on") => Ok(true),
            Some(value) if matches!(value.as_str(), "0" | "false" | "no" | "off") => Ok(false),
            Some(_) => Err(ConfigError::Invalid(name)),
        }
    }

    fn secret(&self, name: &'static str) -> Result<Option<Vec<u8>>, ConfigError> {
        match (self.lookup)(name).filter(|value| !value.is_empty()) {
            None => Ok(None),
            Some(value) if value.len() < MIN_SECRET_LENGTH => Err(ConfigError::Invalid(name)),
            Some(value) => Ok(Some(value.into_bytes())),
        }
    }
}

impl Config {
    /// Reads the process environment.
    pub fn from_env() -> Result<Config, ConfigError> {
        Config::from_lookup(&|name: &str| std::env::var(name).ok())
    }

    /// Reads settings through `lookup` (tests pass a map).
    pub fn from_lookup<F: Fn(&str) -> Option<String>>(lookup: &F) -> Result<Config, ConfigError> {
        let env = Env { lookup };
        let defaults = Limits::default();
        let current = env
            .secret("DOCPROC_SHARED_SECRET")?
            .ok_or(ConfigError::Missing("DOCPROC_SHARED_SECRET"))?;
        let mut secrets = vec![current];
        if let Some(previous) = env.secret("DOCPROC_SHARED_SECRET_PREVIOUS")? {
            secrets.push(previous);
        }
        let log_format = match env.raw("DOCPROC_LOG_FORMAT") {
            None => LogFormat::Json,
            Some(value) => {
                LogFormat::parse(&value).ok_or(ConfigError::Invalid("DOCPROC_LOG_FORMAT"))?
            }
        };
        let limits = Limits {
            max_request_bytes: env
                .parsed("DOCPROC_MAX_REQUEST_BYTES", defaults.max_request_bytes)?,
            max_file_bytes: env.parsed("DOCPROC_MAX_FILE_BYTES", defaults.max_file_bytes)?,
            max_pages: env.parsed("DOCPROC_MAX_PAGES", defaults.max_pages)?,
            max_page_pixels: env.parsed("DOCPROC_MAX_PAGE_PIXELS", defaults.max_page_pixels)?,
            max_decompressed_bytes: env.parsed(
                "DOCPROC_MAX_DECOMPRESSED_BYTES",
                defaults.max_decompressed_bytes,
            )?,
            max_job_memory_bytes: env.parsed(
                "DOCPROC_MAX_JOB_MEMORY_BYTES",
                defaults.max_job_memory_bytes,
            )?,
            page_timeout_ms: env.parsed("DOCPROC_PAGE_TIMEOUT_MS", defaults.page_timeout_ms)?,
            request_timeout_ms: env
                .parsed("DOCPROC_REQUEST_TIMEOUT_MS", defaults.request_timeout_ms)?,
            max_concurrent_jobs: env
                .parsed("DOCPROC_MAX_CONCURRENT_JOBS", defaults.max_concurrent_jobs)?,
            max_queued_jobs: env.parsed("DOCPROC_MAX_QUEUED_JOBS", defaults.max_queued_jobs)?,
            retry_after_seconds: env
                .parsed("DOCPROC_RETRY_AFTER_SECONDS", defaults.retry_after_seconds)?,
        };
        limits
            .validate()
            .map_err(|error| ConfigError::Invalid(error.0))?;
        let token_max_ttl_seconds: u64 = env.parsed("DOCPROC_TOKEN_MAX_TTL_SECONDS", 300)?;
        if token_max_ttl_seconds == 0 || token_max_ttl_seconds > 3600 {
            return Err(ConfigError::Invalid("DOCPROC_TOKEN_MAX_TTL_SECONDS"));
        }
        let token_clock_skew_seconds: u64 = env.parsed("DOCPROC_TOKEN_CLOCK_SKEW_SECONDS", 30)?;
        if token_clock_skew_seconds > 300 {
            return Err(ConfigError::Invalid("DOCPROC_TOKEN_CLOCK_SKEW_SECONDS"));
        }
        let nonce_cache_size: usize =
            env.parsed("DOCPROC_NONCE_CACHE_SIZE", DEFAULT_NONCE_CACHE_SIZE)?;
        if nonce_cache_size == 0 || nonce_cache_size > MAX_NONCE_CACHE_SIZE {
            return Err(ConfigError::Invalid("DOCPROC_NONCE_CACHE_SIZE"));
        }
        let s3_timeout_ms: u64 = env.parsed("DOCPROC_S3_TIMEOUT_MS", 10_000)?;
        let ready_timeout_ms: u64 = env.parsed("DOCPROC_READY_TIMEOUT_MS", 2_000)?;
        if s3_timeout_ms == 0 {
            return Err(ConfigError::Invalid("DOCPROC_S3_TIMEOUT_MS"));
        }
        if ready_timeout_ms == 0 {
            return Err(ConfigError::Invalid("DOCPROC_READY_TIMEOUT_MS"));
        }
        let ocr_languages = env
            .raw("DOCPROC_OCR_LANGUAGES")
            .unwrap_or_else(|| DEFAULT_OCR_LANGUAGES.to_string());
        let ocr = OcrConfig {
            pdfium_library: env.raw("DOCPROC_PDFIUM_LIBRARY").map(PathBuf::from),
            tessdata_prefix: env.raw("DOCPROC_TESSDATA_PREFIX"),
            languages: parse_installed_languages(&ocr_languages)
                .ok_or(ConfigError::Invalid("DOCPROC_OCR_LANGUAGES"))?,
            threads: env.parsed("DOCPROC_OCR_THREADS", default_threads())?,
        };
        if ocr.threads == 0 || ocr.threads > MAX_OCR_THREADS {
            return Err(ConfigError::Invalid("DOCPROC_OCR_THREADS"));
        }
        let extract_threads: usize = env.parsed("DOCPROC_EXTRACT_THREADS", default_threads())?;
        if extract_threads == 0 || extract_threads > MAX_OCR_THREADS {
            return Err(ConfigError::Invalid("DOCPROC_EXTRACT_THREADS"));
        }
        let worker_memory_bytes: u64 = env.parsed(
            "DOCPROC_WORKER_MEMORY_BYTES",
            limits.max_job_memory_bytes.max(MIN_WORKER_MEMORY_BYTES),
        )?;
        if worker_memory_bytes < MIN_WORKER_MEMORY_BYTES {
            return Err(ConfigError::Invalid("DOCPROC_WORKER_MEMORY_BYTES"));
        }
        let endpoint = env.required("DOCPROC_S3_ENDPOINT")?;
        if !(endpoint.starts_with("http://") || endpoint.starts_with("https://")) {
            return Err(ConfigError::Invalid("DOCPROC_S3_ENDPOINT"));
        }
        Ok(Config {
            bind_addr: env.parsed("DOCPROC_BIND_ADDR", SocketAddr::from(([0, 0, 0, 0], 8091)))?,
            metrics_bind_addr: env.parsed(
                "DOCPROC_METRICS_BIND_ADDR",
                SocketAddr::from(([0, 0, 0, 0], 9091)),
            )?,
            log_format,
            log_level: env
                .raw("DOCPROC_LOG_LEVEL")
                .unwrap_or_else(|| "info".to_string()),
            secrets,
            token_max_ttl_seconds,
            token_clock_skew_seconds,
            nonce_cache_size,
            limits,
            s3: S3Config {
                endpoint,
                region: env
                    .raw("DOCPROC_S3_REGION")
                    .unwrap_or_else(|| "us-east-1".to_string()),
                bucket: env.required("DOCPROC_S3_BUCKET")?,
                access_key: env.required("DOCPROC_S3_ACCESS_KEY")?,
                secret_key: env.required("DOCPROC_S3_SECRET_KEY")?,
                path_style: env.boolean("DOCPROC_S3_PATH_STYLE", true)?,
                request_timeout: Duration::from_millis(s3_timeout_ms),
            },
            ready_timeout: Duration::from_millis(ready_timeout_ms),
            ocr,
            extract_threads,
            isolate_pdfium: env.boolean("DOCPROC_ISOLATE_PDFIUM", true)?,
            worker_memory_bytes,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    const SECRET: &str = "0123456789abcdef0123456789abcdef";

    fn base() -> HashMap<&'static str, String> {
        HashMap::from([
            ("DOCPROC_SHARED_SECRET", SECRET.to_string()),
            ("DOCPROC_S3_ENDPOINT", "http://seaweedfs:8333".to_string()),
            ("DOCPROC_S3_BUCKET", "documents".to_string()),
            ("DOCPROC_S3_ACCESS_KEY", "docproc".to_string()),
            ("DOCPROC_S3_SECRET_KEY", "docproc-secret-key".to_string()),
        ])
    }

    fn load(env: &HashMap<&'static str, String>) -> Result<Config, ConfigError> {
        Config::from_lookup(&|name: &str| env.get(name).cloned())
    }

    fn with(name: &'static str, value: &str) -> Result<Config, ConfigError> {
        let mut env = base();
        env.insert(name, value.to_string());
        load(&env)
    }

    #[test]
    fn defaults() {
        let Ok(config) = load(&base()) else {
            unreachable!("base config refused");
        };
        assert_eq!(config.bind_addr.to_string(), "0.0.0.0:8091");
        assert_eq!(config.metrics_bind_addr.to_string(), "0.0.0.0:9091");
        assert_eq!(config.log_format, LogFormat::Json);
        assert_eq!(config.log_level, "info");
        assert_eq!(config.secrets, vec![SECRET.as_bytes().to_vec()]);
        assert_eq!(config.token_max_ttl_seconds, 300);
        assert_eq!(config.token_clock_skew_seconds, 30);
        assert_eq!(config.nonce_cache_size, 100_000);
        assert_eq!(config.limits, Limits::default());
        assert_eq!(config.s3.region, "us-east-1");
        assert!(config.s3.path_style);
        assert_eq!(config.s3.request_timeout, Duration::from_secs(10));
        assert_eq!(config.ready_timeout, Duration::from_secs(2));
        assert_eq!(config.ocr.pdfium_library, None);
        assert_eq!(config.ocr.tessdata_prefix, None);
        assert_eq!(
            config.ocr.languages,
            vec!["eng", "deu", "spa", "fra", "ara", "fas"]
        );
        assert_eq!(config.ocr.threads, default_threads());
        assert!(config.ocr.threads >= 1);
        assert_eq!(config.extract_threads, default_threads());
        assert!(config.isolate_pdfium);
        assert_eq!(config.worker_memory_bytes, 1_073_741_824);
    }

    #[test]
    fn overrides() {
        let mut env = base();
        env.insert("DOCPROC_SHARED_SECRET_PREVIOUS", "f".repeat(40));
        env.insert("DOCPROC_LOG_FORMAT", "text".into());
        env.insert("DOCPROC_LOG_LEVEL", "debug".into());
        env.insert("DOCPROC_BIND_ADDR", "127.0.0.1:1".into());
        env.insert("DOCPROC_MAX_CONCURRENT_JOBS", " 4 ".into());
        env.insert("DOCPROC_S3_PATH_STYLE", "off".into());
        env.insert("DOCPROC_S3_REGION", "eu-central-1".into());
        env.insert(
            "DOCPROC_PDFIUM_LIBRARY",
            "/opt/pdfium/lib/libpdfium.so".into(),
        );
        env.insert("DOCPROC_TESSDATA_PREFIX", "/usr/share/tessdata".into());
        env.insert("DOCPROC_OCR_LANGUAGES", "eng, deu".into());
        env.insert("DOCPROC_OCR_THREADS", "3".into());
        env.insert("DOCPROC_EXTRACT_THREADS", "5".into());
        env.insert("DOCPROC_NONCE_CACHE_SIZE", "64".into());
        env.insert("DOCPROC_ISOLATE_PDFIUM", "false".into());
        env.insert("DOCPROC_WORKER_MEMORY_BYTES", "300000000".into());
        let Ok(config) = load(&env) else {
            unreachable!("overrides refused");
        };
        assert_eq!(config.secrets.len(), 2);
        assert_eq!(config.log_format, LogFormat::Text);
        assert_eq!(config.log_level, "debug");
        assert_eq!(config.bind_addr.to_string(), "127.0.0.1:1");
        assert_eq!(config.limits.max_concurrent_jobs, 4);
        assert!(!config.s3.path_style);
        assert_eq!(config.s3.region, "eu-central-1");
        assert_eq!(
            config.ocr.pdfium_library,
            Some(PathBuf::from("/opt/pdfium/lib/libpdfium.so"))
        );
        assert_eq!(
            config.ocr.tessdata_prefix.as_deref(),
            Some("/usr/share/tessdata")
        );
        assert_eq!(config.ocr.languages, vec!["eng", "deu"]);
        assert_eq!(config.ocr.threads, 3);
        assert_eq!(config.extract_threads, 5);
        assert_eq!(config.nonce_cache_size, 64);
        assert!(!config.isolate_pdfium);
        assert_eq!(config.worker_memory_bytes, 300_000_000);
        assert!(with("DOCPROC_S3_PATH_STYLE", "YES").is_ok_and(|c| c.s3.path_style));
    }

    #[test]
    fn missing_settings_are_named() {
        for name in [
            "DOCPROC_SHARED_SECRET",
            "DOCPROC_S3_ENDPOINT",
            "DOCPROC_S3_BUCKET",
            "DOCPROC_S3_ACCESS_KEY",
            "DOCPROC_S3_SECRET_KEY",
        ] {
            let mut env = base();
            env.insert(name, "  ".to_string());
            if name == "DOCPROC_SHARED_SECRET" {
                env.insert(name, String::new());
            }
            assert_eq!(load(&env).err(), Some(ConfigError::Missing(name)), "{name}");
        }
    }

    #[test]
    fn invalid_settings_are_named_without_values() {
        let cases = [
            ("DOCPROC_SHARED_SECRET", "short"),
            ("DOCPROC_SHARED_SECRET_PREVIOUS", "short"),
            ("DOCPROC_LOG_FORMAT", "xml"),
            ("DOCPROC_BIND_ADDR", "nowhere"),
            ("DOCPROC_MAX_PAGES", "-1"),
            ("DOCPROC_MAX_PAGES", "0"),
            ("DOCPROC_TOKEN_MAX_TTL_SECONDS", "0"),
            ("DOCPROC_TOKEN_MAX_TTL_SECONDS", "3601"),
            ("DOCPROC_TOKEN_CLOCK_SKEW_SECONDS", "301"),
            ("DOCPROC_S3_TIMEOUT_MS", "0"),
            ("DOCPROC_READY_TIMEOUT_MS", "0"),
            ("DOCPROC_S3_ENDPOINT", "seaweedfs:8333"),
            ("DOCPROC_S3_PATH_STYLE", "maybe"),
            ("DOCPROC_MAX_PAGE_PIXELS", "2147483648"),
            ("DOCPROC_OCR_LANGUAGES", "eng,EN"),
            ("DOCPROC_OCR_LANGUAGES", " , "),
            ("DOCPROC_OCR_THREADS", "0"),
            ("DOCPROC_OCR_THREADS", "257"),
            ("DOCPROC_OCR_THREADS", "many"),
            ("DOCPROC_EXTRACT_THREADS", "0"),
            ("DOCPROC_EXTRACT_THREADS", "257"),
            ("DOCPROC_NONCE_CACHE_SIZE", "0"),
            ("DOCPROC_NONCE_CACHE_SIZE", "10000001"),
            ("DOCPROC_ISOLATE_PDFIUM", "sometimes"),
            ("DOCPROC_WORKER_MEMORY_BYTES", "268435455"),
            ("DOCPROC_WORKER_MEMORY_BYTES", "lots"),
        ];
        for (name, value) in cases {
            let error = with(name, value).err();
            assert_eq!(error, Some(ConfigError::Invalid(name)), "{name}={value}");
            let message = error.map(|e| e.to_string()).unwrap_or_default();
            assert_eq!(message, format!("{name} is invalid"));
        }
        assert_eq!(
            ConfigError::Missing("DOCPROC_S3_BUCKET").to_string(),
            "DOCPROC_S3_BUCKET is required"
        );
    }

    #[test]
    fn debug_redacts_secrets() {
        let Ok(config) = load(&base()) else {
            unreachable!("base config refused");
        };
        let debug = format!("{config:?}");
        assert!(!debug.contains(SECRET));
        assert!(!debug.contains("docproc-secret-key"));
        assert!(debug.contains("<1 redacted>"));
    }
}
