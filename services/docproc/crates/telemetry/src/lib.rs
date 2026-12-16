//! Logging and Prometheus metrics for rudix-docproc.
//!
//! Logs carry IDs, sizes, durations, and error codes only: never document text, object
//! contents, tokens, or secrets. Metric labels are bounded (operation names, error codes,
//! fixed reason labels).

use prometheus::{
    Encoder, Histogram, HistogramOpts, HistogramVec, IntCounter, IntCounterVec, IntGauge,
    IntGaugeVec, Opts, Registry, TextEncoder,
};
use thiserror::Error;
use tracing_subscriber::fmt::writer::BoxMakeWriter;
use tracing_subscriber::EnvFilter;

/// Log output format (`DOCPROC_LOG_FORMAT`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LogFormat {
    /// One JSON object per line (default; what the log pipeline parses).
    Json,
    /// Human-readable lines for local development.
    Text,
}

impl LogFormat {
    /// Parses `json` or `text` (case-insensitive).
    pub fn parse(value: &str) -> Option<LogFormat> {
        match value.to_ascii_lowercase().as_str() {
            "json" => Some(LogFormat::Json),
            "text" => Some(LogFormat::Text),
            _ => None,
        }
    }
}

/// Installs the global subscriber. `filter` is an `EnvFilter` directive such as `info`.
/// Returns `false` when a subscriber was already installed (tests, repeated calls).
pub fn init_tracing(format: LogFormat, filter: &str) -> bool {
    init(format, filter, BoxMakeWriter::new(std::io::stdout))
}

/// As [`init_tracing`], writing to stderr: a PDFium worker process answers on stdout.
pub fn init_worker_tracing(format: LogFormat, filter: &str) -> bool {
    init(format, filter, BoxMakeWriter::new(std::io::stderr))
}

fn init(format: LogFormat, filter: &str, writer: BoxMakeWriter) -> bool {
    let filter = EnvFilter::try_new(filter).unwrap_or_else(|_| EnvFilter::new("info"));
    let builder = tracing_subscriber::fmt()
        .with_env_filter(filter)
        .with_writer(writer)
        .with_target(false);
    match format {
        LogFormat::Json => builder
            .json()
            .flatten_event(true)
            .with_current_span(false)
            .try_init()
            .is_ok(),
        LogFormat::Text => builder.with_ansi(false).try_init().is_ok(),
    }
}

/// Metric registration or encoding failed.
#[derive(Debug, Error)]
#[error("metrics error")]
pub struct MetricsError(#[from] prometheus::Error);

/// The service's metrics, in their own registry.
#[derive(Clone, Debug)]
pub struct Metrics {
    registry: Registry,
    /// Requests per operation and outcome (`ok` or an error code).
    pub requests: IntCounterVec,
    /// Request duration per operation, seconds.
    pub duration: HistogramVec,
    /// Jobs running now.
    pub jobs_in_flight: IntGauge,
    /// Jobs waiting for a slot now.
    pub jobs_queued: IntGauge,
    /// Requests refused before running, per reason (auth failure kind, `busy`, `too_large`).
    pub rejections: IntCounterVec,
    /// Constant 1, labelled with the build version.
    pub build_info: IntGaugeVec,
    /// OCR pages by outcome: `completed` or the page warning code (R15-04).
    pub ocr_pages: IntCounterVec,
    /// Rendering plus recognition time of one OCR page, seconds.
    pub ocr_page_duration: Histogram,
    /// OCR requests answered from a stored result of the same request (retries).
    pub ocr_reused: IntCounter,
    /// Extracted PDF pages by outcome: `completed` or the page warning code (R15-05).
    pub extract_pages: IntCounterVec,
    /// Tables found by detector (`ruled`, `whitespace`).
    pub extract_tables: IntCounterVec,
    /// Extractions that route the document to the Python path, by reason.
    pub extract_routes: IntCounterVec,
    /// Extraction requests answered from a stored result of the same request (retries).
    pub extract_reused: IntCounter,
    /// Text jobs (`chunk`, `normalize-scan`) by outcome: `computed` or `reused` (R15-06).
    pub text_jobs: IntCounterVec,
    /// Chunks produced, by strategy (R15-06).
    pub chunks: IntCounterVec,
    /// DLP findings counted by `normalize-scan`, by category (counts only, R15-06).
    pub dlp_findings: IntCounterVec,
    /// PDFium worker processes by how they ended: `ok`, `killed` (the request stopped
    /// waiting), `crashed` (signal, non-zero exit, or no valid answer), `spawn_failed`.
    pub worker_exits: IntCounterVec,
}

impl Metrics {
    /// Registers every metric in a fresh registry.
    pub fn new(version: &str) -> Result<Metrics, MetricsError> {
        let registry = Registry::new();
        let requests = IntCounterVec::new(
            Opts::new(
                "rudix_docproc_requests_total",
                "Operation requests by outcome",
            ),
            &["operation", "outcome"],
        )?;
        let duration = HistogramVec::new(
            HistogramOpts::new(
                "rudix_docproc_request_duration_seconds",
                "Operation request duration",
            )
            .buckets(vec![
                0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0,
            ]),
            &["operation"],
        )?;
        let jobs_in_flight = IntGauge::new("rudix_docproc_jobs_in_flight", "Jobs running")?;
        let jobs_queued = IntGauge::new("rudix_docproc_jobs_queued", "Jobs waiting for a slot")?;
        let rejections = IntCounterVec::new(
            Opts::new(
                "rudix_docproc_rejections_total",
                "Requests refused before running",
            ),
            &["reason"],
        )?;
        let build_info = IntGaugeVec::new(
            Opts::new("rudix_docproc_build_info", "Build information"),
            &["version"],
        )?;
        let ocr_pages = IntCounterVec::new(
            Opts::new("rudix_docproc_ocr_pages_total", "OCR pages by outcome"),
            &["outcome"],
        )?;
        let ocr_page_duration = Histogram::with_opts(
            HistogramOpts::new(
                "rudix_docproc_ocr_page_duration_seconds",
                "Rendering plus recognition time of one OCR page",
            )
            .buckets(vec![0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0]),
        )?;
        let ocr_reused = IntCounter::new(
            "rudix_docproc_ocr_reused_total",
            "OCR requests answered from a stored result",
        )?;
        let extract_pages = IntCounterVec::new(
            Opts::new(
                "rudix_docproc_extract_pages_total",
                "Extracted PDF pages by outcome",
            ),
            &["outcome"],
        )?;
        let extract_tables = IntCounterVec::new(
            Opts::new(
                "rudix_docproc_extract_tables_total",
                "Tables found by detector",
            ),
            &["detector"],
        )?;
        let extract_routes = IntCounterVec::new(
            Opts::new(
                "rudix_docproc_extract_routes_total",
                "Extractions routed to the Python path, by reason",
            ),
            &["reason"],
        )?;
        let extract_reused = IntCounter::new(
            "rudix_docproc_extract_reused_total",
            "Extraction requests answered from a stored result",
        )?;
        let text_jobs = IntCounterVec::new(
            Opts::new("rudix_docproc_text_jobs_total", "Text jobs by outcome"),
            &["operation", "outcome"],
        )?;
        let chunks = IntCounterVec::new(
            Opts::new("rudix_docproc_chunks_total", "Chunks produced, by strategy"),
            &["strategy"],
        )?;
        let dlp_findings = IntCounterVec::new(
            Opts::new(
                "rudix_docproc_dlp_findings_total",
                "DLP findings counted, by category",
            ),
            &["category"],
        )?;
        let worker_exits = IntCounterVec::new(
            Opts::new(
                "rudix_docproc_worker_exits_total",
                "PDFium worker processes by outcome",
            ),
            &["outcome"],
        )?;
        registry.register(Box::new(requests.clone()))?;
        registry.register(Box::new(duration.clone()))?;
        registry.register(Box::new(jobs_in_flight.clone()))?;
        registry.register(Box::new(jobs_queued.clone()))?;
        registry.register(Box::new(rejections.clone()))?;
        registry.register(Box::new(build_info.clone()))?;
        registry.register(Box::new(ocr_pages.clone()))?;
        registry.register(Box::new(ocr_page_duration.clone()))?;
        registry.register(Box::new(ocr_reused.clone()))?;
        registry.register(Box::new(extract_pages.clone()))?;
        registry.register(Box::new(extract_tables.clone()))?;
        registry.register(Box::new(extract_routes.clone()))?;
        registry.register(Box::new(extract_reused.clone()))?;
        registry.register(Box::new(text_jobs.clone()))?;
        registry.register(Box::new(chunks.clone()))?;
        registry.register(Box::new(dlp_findings.clone()))?;
        registry.register(Box::new(worker_exits.clone()))?;
        build_info.with_label_values(&[version]).set(1);
        Ok(Metrics {
            registry,
            requests,
            duration,
            jobs_in_flight,
            jobs_queued,
            rejections,
            build_info,
            ocr_pages,
            ocr_page_duration,
            ocr_reused,
            extract_pages,
            extract_tables,
            extract_routes,
            extract_reused,
            text_jobs,
            chunks,
            dlp_findings,
            worker_exits,
        })
    }

    /// The Prometheus text exposition of every metric.
    pub fn render(&self) -> Result<String, MetricsError> {
        let mut buffer = Vec::new();
        TextEncoder::new().encode(&self.registry.gather(), &mut buffer)?;
        Ok(String::from_utf8_lossy(&buffer).into_owned())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_log_formats() {
        assert_eq!(LogFormat::parse("json"), Some(LogFormat::Json));
        assert_eq!(LogFormat::parse("TEXT"), Some(LogFormat::Text));
        assert_eq!(LogFormat::parse("xml"), None);
    }

    #[test]
    fn tracing_installs_once() {
        // The first call in this process wins; later calls report false.
        let first = init_tracing(LogFormat::Json, "not a [valid filter");
        assert!(!init_tracing(LogFormat::Text, "info"));
        assert!(!init_tracing(LogFormat::Json, "info") || first);
        assert!(!init_worker_tracing(LogFormat::Json, "info") || first);
    }

    #[test]
    fn renders_registered_metrics() {
        let Ok(metrics) = Metrics::new("0.1.0") else {
            unreachable!("metrics registration failed");
        };
        metrics.requests.with_label_values(&["ocr", "ok"]).inc();
        metrics.duration.with_label_values(&["ocr"]).observe(0.2);
        metrics.jobs_in_flight.set(1);
        metrics.jobs_queued.set(2);
        metrics.rejections.with_label_values(&["busy"]).inc();
        metrics.ocr_pages.with_label_values(&["completed"]).inc();
        metrics.ocr_page_duration.observe(0.3);
        metrics.ocr_reused.inc();
        metrics
            .extract_pages
            .with_label_values(&["completed"])
            .inc();
        metrics.extract_tables.with_label_values(&["ruled"]).inc();
        metrics
            .extract_routes
            .with_label_values(&["rotated_page"])
            .inc();
        metrics.extract_reused.inc();
        metrics
            .text_jobs
            .with_label_values(&["chunk", "computed"])
            .inc();
        metrics.chunks.with_label_values(&["page_aware"]).inc();
        metrics.dlp_findings.with_label_values(&["ssn"]).inc();
        metrics.worker_exits.with_label_values(&["killed"]).inc();
        let text = metrics.render().unwrap_or_default();
        for needle in [
            "rudix_docproc_requests_total{operation=\"ocr\",outcome=\"ok\"} 1",
            "rudix_docproc_request_duration_seconds_count{operation=\"ocr\"} 1",
            "rudix_docproc_jobs_in_flight 1",
            "rudix_docproc_jobs_queued 2",
            "rudix_docproc_rejections_total{reason=\"busy\"} 1",
            "rudix_docproc_build_info{version=\"0.1.0\"} 1",
            "rudix_docproc_ocr_pages_total{outcome=\"completed\"} 1",
            "rudix_docproc_ocr_page_duration_seconds_count 1",
            "rudix_docproc_ocr_reused_total 1",
            "rudix_docproc_extract_pages_total{outcome=\"completed\"} 1",
            "rudix_docproc_extract_tables_total{detector=\"ruled\"} 1",
            "rudix_docproc_extract_routes_total{reason=\"rotated_page\"} 1",
            "rudix_docproc_extract_reused_total 1",
            "rudix_docproc_text_jobs_total{operation=\"chunk\",outcome=\"computed\"} 1",
            "rudix_docproc_chunks_total{strategy=\"page_aware\"} 1",
            "rudix_docproc_dlp_findings_total{category=\"ssn\"} 1",
            "rudix_docproc_worker_exits_total{outcome=\"killed\"} 1",
        ] {
            assert!(text.contains(needle), "{needle}");
        }
        assert_eq!(
            MetricsError(prometheus::Error::Msg("x".into())).to_string(),
            "metrics error"
        );
    }
}
