//! The worker side (`rudix-docproc worker`): reads one request and the PDF from stdin,
//! binds PDFium (and Tesseract for OCR), runs the job, writes one answer to stdout, and
//! exits. Logs go to stderr and carry no document bytes, keys, or tokens.
//!
//! The worker reads only the variables [`super::env::child_env`] passes; it never sees a
//! secret, never touches storage, and never listens on a socket.

use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::AtomicBool;
use std::sync::Arc;

use docproc_core::Limits;
use docproc_ocr::{OcrEngine, PdfiumRasterizer, TesseractRecognizer};
use docproc_pdf::{bind_pdfium, ExtractEngine, OpenError, PdfiumSource};
use docproc_telemetry::{init_worker_tracing, LogFormat};

use super::jobs::{extract_job, ocr_job};
use super::protocol::{
    from_payload, read_frame, to_payload, write_frame, ExtractRequest, OcrRequest, OpenFailure,
    WorkerRequest, WorkerResponse, MAX_HEADER_BYTES,
};

/// Exit status of a worker that could not read its request or write its answer.
pub const EXIT_PROTOCOL: u8 = 2;
/// Exit status of a worker whose settings are unusable (PDFium missing or not loading).
pub const EXIT_SETUP: u8 = 3;

/// The worker's settings, from the variables the parent passes.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WorkerSettings {
    /// `DOCPROC_PDFIUM_LIBRARY`.
    pub pdfium_library: Option<PathBuf>,
    /// `DOCPROC_TESSDATA_PREFIX`.
    pub tessdata_prefix: Option<String>,
    /// `DOCPROC_OCR_THREADS`.
    pub ocr_threads: usize,
    /// `DOCPROC_EXTRACT_THREADS`.
    pub extract_threads: usize,
    /// `DOCPROC_MAX_FILE_BYTES`: the largest PDF frame accepted.
    pub max_file_bytes: u64,
    /// `DOCPROC_LOG_FORMAT`.
    pub log_format: LogFormat,
    /// `DOCPROC_LOG_LEVEL`.
    pub log_level: String,
}

impl WorkerSettings {
    /// Reads the settings through `lookup`; unset or invalid values take the defaults (the
    /// parent validated them already).
    pub fn from_lookup<F: Fn(&str) -> Option<String>>(lookup: &F) -> WorkerSettings {
        let raw = |name: &str| lookup(name).filter(|value| !value.trim().is_empty());
        let number = |name: &str, default: u64| {
            raw(name)
                .and_then(|value| value.trim().parse::<u64>().ok())
                .filter(|value| *value > 0)
                .unwrap_or(default)
        };
        let threads = |name: &str| usize::try_from(number(name, 1)).unwrap_or(1);
        WorkerSettings {
            pdfium_library: raw("DOCPROC_PDFIUM_LIBRARY").map(PathBuf::from),
            tessdata_prefix: raw("DOCPROC_TESSDATA_PREFIX"),
            ocr_threads: threads("DOCPROC_OCR_THREADS"),
            extract_threads: threads("DOCPROC_EXTRACT_THREADS"),
            max_file_bytes: number("DOCPROC_MAX_FILE_BYTES", Limits::default().max_file_bytes),
            log_format: raw("DOCPROC_LOG_FORMAT")
                .and_then(|value| LogFormat::parse(&value))
                .unwrap_or(LogFormat::Json),
            log_level: raw("DOCPROC_LOG_LEVEL").unwrap_or_else(|| "info".to_string()),
        }
    }
}

/// Why the worker stopped without an answer. Fixed codes only.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Stop {
    Protocol,
    Setup,
}

impl Stop {
    fn exit_code(self) -> u8 {
        match self {
            Stop::Protocol => EXIT_PROTOCOL,
            Stop::Setup => EXIT_SETUP,
        }
    }
}

fn open_failure(error: OpenError) -> OpenFailure {
    match error {
        OpenError::Encrypted => OpenFailure::Encrypted,
        OpenError::Malformed => OpenFailure::Malformed,
    }
}

fn pdfium(settings: &WorkerSettings) -> Result<Arc<docproc_pdf::Pdfium>, Stop> {
    let library = settings.pdfium_library.as_ref().ok_or(Stop::Setup)?;
    bind_pdfium(library).map_err(|_| Stop::Setup)
}

fn extract(
    settings: &WorkerSettings,
    request: &ExtractRequest,
    pdf: &[u8],
) -> Result<WorkerResponse, Stop> {
    let source = PdfiumSource::new(pdfium(settings)?);
    let engine =
        ExtractEngine::new(Arc::new(source), settings.extract_threads).map_err(|_| Stop::Setup)?;
    Ok(
        match engine.run(pdf, &extract_job(request), &AtomicBool::new(false)) {
            Ok(run) => WorkerResponse::Extract {
                page_count: run.page_count,
                pages: run.pages,
            },
            Err(error) => WorkerResponse::OpenError(open_failure(error)),
        },
    )
}

fn ocr(
    settings: &WorkerSettings,
    request: &OcrRequest,
    pdf: &[u8],
) -> Result<WorkerResponse, Stop> {
    let rasterizer = PdfiumRasterizer::from_pdfium(pdfium(settings)?);
    let recognizer = TesseractRecognizer::new(settings.tessdata_prefix.clone());
    let engine = OcrEngine::new(
        Arc::new(rasterizer),
        Arc::new(recognizer),
        settings.ocr_threads,
    )
    .map_err(|_| Stop::Setup)?;
    let pages = engine.run(pdf, &ocr_job(request), &AtomicBool::new(false));
    Ok(WorkerResponse::Ocr { pages })
}

fn serve(settings: &WorkerSettings) -> Result<(), Stop> {
    let mut stdin = std::io::stdin().lock();
    let header = read_frame(&mut stdin, MAX_HEADER_BYTES).map_err(|_| Stop::Protocol)?;
    let request: WorkerRequest = from_payload(&header).map_err(|_| Stop::Protocol)?;
    let pdf = read_frame(&mut stdin, settings.max_file_bytes).map_err(|_| Stop::Protocol)?;
    let response = match &request {
        WorkerRequest::Extract(request) => extract(settings, request, &pdf)?,
        WorkerRequest::Ocr(request) => ocr(settings, request, &pdf)?,
    };
    let payload = to_payload(&response).map_err(|_| Stop::Protocol)?;
    let mut stdout = std::io::stdout().lock();
    write_frame(&mut stdout, &payload).map_err(|_| Stop::Protocol)?;
    stdout.flush().map_err(|_| Stop::Protocol)
}

/// Runs one job from stdin to stdout and returns the process exit code. The caller exits
/// at once with it (no PDFium teardown is waited for).
pub fn run_worker() -> u8 {
    let settings = WorkerSettings::from_lookup(&|name: &str| std::env::var(name).ok());
    init_worker_tracing(settings.log_format, &settings.log_level);
    match serve(&settings) {
        Ok(()) => 0,
        Err(stop) => {
            tracing::warn!(reason = ?stop, "worker stopped without an answer");
            stop.exit_code()
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    #[test]
    fn settings_from_the_passed_variables() {
        let env = HashMap::from([
            ("DOCPROC_PDFIUM_LIBRARY", "/opt/pdfium/lib/libpdfium.so"),
            ("DOCPROC_TESSDATA_PREFIX", "/usr/share/tessdata"),
            ("DOCPROC_OCR_THREADS", "3"),
            ("DOCPROC_EXTRACT_THREADS", " 5 "),
            ("DOCPROC_MAX_FILE_BYTES", "1024"),
            ("DOCPROC_LOG_FORMAT", "text"),
            ("DOCPROC_LOG_LEVEL", "debug"),
        ]);
        let settings =
            WorkerSettings::from_lookup(&|name: &str| env.get(name).map(|v| v.to_string()));
        assert_eq!(
            settings.pdfium_library,
            Some(PathBuf::from("/opt/pdfium/lib/libpdfium.so"))
        );
        assert_eq!(
            settings.tessdata_prefix.as_deref(),
            Some("/usr/share/tessdata")
        );
        assert_eq!(settings.ocr_threads, 3);
        assert_eq!(settings.extract_threads, 5);
        assert_eq!(settings.max_file_bytes, 1024);
        assert_eq!(settings.log_format, LogFormat::Text);
        assert_eq!(settings.log_level, "debug");
    }

    #[test]
    fn missing_or_invalid_variables_take_defaults() {
        let env = HashMap::from([("DOCPROC_OCR_THREADS", "0"), ("DOCPROC_LOG_FORMAT", "xml")]);
        let settings =
            WorkerSettings::from_lookup(&|name: &str| env.get(name).map(|v| v.to_string()));
        assert_eq!(settings.pdfium_library, None);
        assert_eq!(settings.ocr_threads, 1);
        assert_eq!(settings.extract_threads, 1);
        assert_eq!(settings.max_file_bytes, Limits::default().max_file_bytes);
        assert_eq!(settings.log_format, LogFormat::Json);
        assert_eq!(settings.log_level, "info");
        assert_eq!(pdfium(&settings).err(), Some(Stop::Setup));
        assert_eq!(Stop::Protocol.exit_code(), EXIT_PROTOCOL);
        assert_eq!(Stop::Setup.exit_code(), EXIT_SETUP);
    }

    #[test]
    fn open_errors_keep_their_kind() {
        assert_eq!(open_failure(OpenError::Encrypted), OpenFailure::Encrypted);
        assert_eq!(open_failure(OpenError::Malformed), OpenFailure::Malformed);
    }
}
