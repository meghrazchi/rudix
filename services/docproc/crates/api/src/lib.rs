//! HTTP API of rudix-docproc (R15-02): routing, token authentication, tenant scoping,
//! limits, health, readiness, and metrics. Operations plug in through [`executor::Executor`]
//! (OCR from R15-04, [`ocr`]; PDF extraction from R15-05, [`extract`]; chunking and
//! normalize-scan from R15-06, [`text`]). PDFium is bound once per process
//! ([`bind_library`]) and shared by OCR and extraction; the text operations need no native
//! library. With `DOCPROC_ISOLATE_PDFIUM` (the default) the PDFium part of each OCR and
//! extraction job runs in a worker process ([`worker`]) the service kills when the request
//! stops waiting.

pub mod app;
pub mod config;
pub mod error;
pub mod executor;
pub mod extract;
pub mod limiter;
pub mod ocr;
pub mod replay;
pub mod text;
pub mod worker;

use std::future::Future;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;

use docproc_ocr::{OcrEngine, PdfiumRasterizer, Rasterizer, Recognizer, TesseractRecognizer};
use docproc_pdf::{bind_pdfium, ExtractEngine, PdfSource, Pdfium, PdfiumSource, PoolError};
use docproc_storage::{ObjectStore, S3Store};
use docproc_telemetry::{init_tracing, Metrics};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};

use crate::app::{metrics_router, router, system_clock, AppState};
use crate::config::{Config, OcrConfig};
use crate::executor::{Executor, ServiceExecutor};
use crate::extract::ExtractOperation;
use crate::limiter::JobLimiter;
use crate::ocr::OcrOperation;
use crate::replay::NonceCache;
use crate::text::TextOperation;
use crate::worker::WorkerRunner;

/// The configured languages Tesseract can start with, in configured order.
pub fn available_languages(configured: &[String], starts: impl Fn(&str) -> bool) -> Vec<String> {
    configured
        .iter()
        .filter(|code| starts(code))
        .cloned()
        .collect()
}

/// The OCR operation from a rasterizer and a recognizer: `None` (OCR off, logged) when no
/// configured language is installed or the pool cannot start.
pub fn ocr_operation(
    config: &OcrConfig,
    rasterizer: Arc<dyn Rasterizer>,
    recognizer: Arc<dyn Recognizer>,
    starts: impl Fn(&str) -> bool,
    metrics: Metrics,
) -> Option<Arc<OcrOperation>> {
    ocr_operation_with(config, rasterizer, recognizer, starts, metrics, None)
}

/// As [`ocr_operation`], running each job in a worker process started by `worker` (`None`:
/// in process).
pub fn ocr_operation_with(
    config: &OcrConfig,
    rasterizer: Arc<dyn Rasterizer>,
    recognizer: Arc<dyn Recognizer>,
    starts: impl Fn(&str) -> bool,
    metrics: Metrics,
    worker: Option<Arc<WorkerRunner>>,
) -> Option<Arc<OcrOperation>> {
    let languages = available_languages(&config.languages, starts);
    let missing: Vec<&str> = config
        .languages
        .iter()
        .filter(|code| !languages.contains(code))
        .map(String::as_str)
        .collect();
    if !missing.is_empty() {
        // Language codes are configuration, not secrets.
        tracing::warn!(missing = ?missing, "ocr traineddata missing; requests naming it are refused");
    }
    if languages.is_empty() {
        tracing::warn!("ocr disabled: no configured Tesseract language is installed");
        return None;
    }
    // With a worker the in-process pool only answers inputs without a PDF header (which
    // never reach it), so it gets one thread; the worker builds the configured pool.
    let pool_threads = if worker.is_some() { 1 } else { config.threads };
    let Ok(engine) = OcrEngine::new(rasterizer, recognizer, pool_threads) else {
        tracing::warn!("ocr disabled: the recognition pool did not start");
        return None;
    };
    tracing::info!(
        threads = config.threads,
        languages = ?languages,
        isolated = worker.is_some(),
        "ocr enabled"
    );
    Some(Arc::new(
        OcrOperation::new(Arc::new(engine), languages, metrics)
            .with_worker(worker)
            .with_threads(config.threads),
    ))
}

/// Binds the PDFium library of the settings once for the process. `None` (OCR and
/// extraction off, both answer `not_implemented`) when it is not configured or does not
/// load; the message never carries the library path.
pub fn bind_library(config: &OcrConfig) -> Option<Arc<Pdfium>> {
    let Some(library) = &config.pdfium_library else {
        tracing::warn!("ocr and extract disabled: DOCPROC_PDFIUM_LIBRARY is not set");
        return None;
    };
    let Ok(pdfium) = bind_pdfium(library) else {
        tracing::warn!("ocr and extract disabled: the PDFium library cannot be loaded");
        return None;
    };
    Some(pdfium)
}

/// The OCR operation over a bound PDFium: checks the traineddata. `None` (OCR off) without
/// PDFium.
pub fn build_ocr(
    config: &OcrConfig,
    pdfium: Option<Arc<Pdfium>>,
    metrics: Metrics,
) -> Option<Arc<OcrOperation>> {
    build_ocr_with(config, pdfium, metrics, None)
}

/// As [`build_ocr`], running each job in a worker process started by `worker`.
pub fn build_ocr_with(
    config: &OcrConfig,
    pdfium: Option<Arc<Pdfium>>,
    metrics: Metrics,
    worker: Option<Arc<WorkerRunner>>,
) -> Option<Arc<OcrOperation>> {
    let rasterizer = PdfiumRasterizer::from_pdfium(pdfium?);
    let recognizer = TesseractRecognizer::new(config.tessdata_prefix.clone());
    let probe = recognizer.clone();
    ocr_operation_with(
        config,
        Arc::new(rasterizer),
        Arc::new(recognizer),
        move |code| probe.check(code),
        metrics,
        worker,
    )
}

/// The extraction operation from a PDF source: `None` (extraction off, logged) when the
/// analysis pool cannot start.
pub fn extract_operation(
    source: Arc<dyn PdfSource>,
    threads: usize,
    metrics: Metrics,
) -> Option<Arc<ExtractOperation>> {
    extract_operation_from(ExtractEngine::new(source, threads), metrics)
}

/// The extraction operation over an engine that may have failed to start: `None`
/// (extraction off, logged) when its analysis pool did not start.
pub fn extract_operation_from(
    engine: Result<ExtractEngine, PoolError>,
    metrics: Metrics,
) -> Option<Arc<ExtractOperation>> {
    extract_operation_with(engine, metrics, None)
}

/// As [`extract_operation_from`], running each job in a worker process started by
/// `worker` (`None`: in process).
pub fn extract_operation_with(
    engine: Result<ExtractEngine, PoolError>,
    metrics: Metrics,
    worker: Option<Arc<WorkerRunner>>,
) -> Option<Arc<ExtractOperation>> {
    let Ok(engine) = engine else {
        tracing::warn!("extract disabled: the analysis pool did not start");
        return None;
    };
    tracing::info!(
        threads = engine.threads(),
        isolated = worker.is_some(),
        "extract enabled"
    );
    Some(Arc::new(
        ExtractOperation::new(Arc::new(engine), metrics).with_worker(worker),
    ))
}

/// The extraction operation over a bound PDFium. `None` (extraction off) without PDFium.
pub fn build_extract(
    pdfium: Option<Arc<Pdfium>>,
    threads: usize,
    metrics: Metrics,
) -> Option<Arc<ExtractOperation>> {
    build_extract_with(pdfium, threads, metrics, None)
}

/// As [`build_extract`], running each job in a worker process started by `worker`.
pub fn build_extract_with(
    pdfium: Option<Arc<Pdfium>>,
    threads: usize,
    metrics: Metrics,
    worker: Option<Arc<WorkerRunner>>,
) -> Option<Arc<ExtractOperation>> {
    let source: Arc<dyn PdfSource> = Arc::new(PdfiumSource::new(pdfium?));
    // With a worker the in-process pool only answers inputs without a PDF header, which
    // return before any analysis; the worker builds the configured pool.
    let pool_threads = if worker.is_some() { 1 } else { threads };
    extract_operation_with(ExtractEngine::new(source, pool_threads), metrics, worker)
}

/// The worker runner when `DOCPROC_ISOLATE_PDFIUM` is on. Fails (the service does not
/// start) when isolation is on but this binary's path cannot be found.
pub fn worker_runner(
    config: &Config,
    metrics: Metrics,
) -> Result<Option<Arc<WorkerRunner>>, String> {
    if !config.isolate_pdfium {
        tracing::warn!("pdfium isolation off: PDFium runs inside the service process");
        return Ok(None);
    }
    WorkerRunner::current_exe(config, metrics)
        .map(|runner| Some(Arc::new(runner)))
        .map_err(|_| "cannot locate the binary for DOCPROC_ISOLATE_PDFIUM".to_string())
}

/// Builds the state from settings, a store, and an executor.
pub fn build_state(
    config: &Config,
    store: Arc<dyn ObjectStore>,
    executor: Arc<dyn Executor>,
    metrics: Metrics,
) -> AppState {
    AppState {
        secrets: Arc::new(config.secrets.clone()),
        token_max_ttl_seconds: config.token_max_ttl_seconds,
        token_clock_skew_seconds: config.token_clock_skew_seconds,
        nonces: Arc::new(NonceCache::new(config.nonce_cache_size)),
        limits: config.limits,
        store,
        executor,
        limiter: Arc::new(JobLimiter::new(
            config.limits.max_concurrent_jobs,
            config.limits.max_queued_jobs,
            metrics.clone(),
        )),
        metrics,
        ready_timeout: config.ready_timeout,
        clock: system_clock(),
    }
}

/// Serves the API and the metrics listener until `shutdown` resolves, then drains.
pub async fn serve<F>(
    api: TcpListener,
    metrics: TcpListener,
    state: AppState,
    shutdown: F,
) -> std::io::Result<()>
where
    F: Future<Output = ()> + Send + 'static,
{
    let (stop, _) = tokio::sync::broadcast::channel::<()>(1);
    let api_stop = stop.subscribe();
    let metrics_stop = stop.subscribe();
    let metrics_app = metrics_router(state.metrics.clone());
    let api_server = axum::serve(api, router(state)).with_graceful_shutdown(wait(api_stop));
    let metrics_server =
        axum::serve(metrics, metrics_app).with_graceful_shutdown(wait(metrics_stop));
    tokio::spawn(async move {
        shutdown.await;
        let _ = stop.send(());
    });
    let (api_result, metrics_result) = tokio::join!(api_server, metrics_server);
    api_result.and(metrics_result)
}

async fn wait(mut receiver: tokio::sync::broadcast::Receiver<()>) {
    let _ = receiver.recv().await;
}

/// Resolves on SIGTERM or Ctrl-C.
pub async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    let terminate = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut signal) => {
                signal.recv().await;
            }
            Err(_) => std::future::pending::<()>().await,
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();
    tokio::select! {
        () = ctrl_c => {},
        () = terminate => {},
    }
}

/// `GET /health` on the loopback address of `bind`'s port; true on `200`. Used by the
/// container health check (`rudix-docproc healthcheck`), which has no curl.
pub async fn healthcheck(bind: SocketAddr) -> bool {
    let address = SocketAddr::from(([127, 0, 0, 1], bind.port()));
    let attempt = async {
        let mut stream = TcpStream::connect(address).await.ok()?;
        stream
            .write_all(b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            .await
            .ok()?;
        let mut head = [0u8; 12];
        stream.read_exact(&mut head).await.ok()?;
        Some(head.starts_with(b"HTTP/1.1 200"))
    };
    matches!(
        tokio::time::timeout(Duration::from_secs(3), attempt).await,
        Ok(Some(true))
    )
}

/// Starts the service from the environment. Errors name a setting, never a value.
pub async fn run_from_env() -> Result<(), String> {
    let config = Config::from_env().map_err(|error| error.to_string())?;
    init_tracing(config.log_format, &config.log_level);
    let metrics = Metrics::new(env!("CARGO_PKG_VERSION")).map_err(|error| error.to_string())?;
    let store = S3Store::new(&config.s3).map_err(|error| error.to_string())?;
    let pdfium = bind_library(&config.ocr);
    let worker = worker_runner(&config, metrics.clone())?;
    let ocr = build_ocr_with(&config.ocr, pdfium.clone(), metrics.clone(), worker.clone());
    let executor = ServiceExecutor::new(ocr)
        .with_extract(build_extract_with(
            pdfium,
            config.extract_threads,
            metrics.clone(),
            worker,
        ))
        .with_text(Some(Arc::new(TextOperation::new(metrics.clone()))));
    let state = build_state(&config, Arc::new(store), Arc::new(executor), metrics);
    let api = TcpListener::bind(config.bind_addr)
        .await
        .map_err(|_| "cannot bind DOCPROC_BIND_ADDR".to_string())?;
    let metrics_listener = TcpListener::bind(config.metrics_bind_addr)
        .await
        .map_err(|_| "cannot bind DOCPROC_METRICS_BIND_ADDR".to_string())?;
    tracing::info!(
        bind = %config.bind_addr,
        metrics_bind = %config.metrics_bind_addr,
        max_concurrent_jobs = config.limits.max_concurrent_jobs,
        max_queued_jobs = config.limits.max_queued_jobs,
        "rudix-docproc started"
    );
    serve(api, metrics_listener, state, shutdown_signal())
        .await
        .map_err(|_| "server error".to_string())?;
    tracing::info!("rudix-docproc stopped");
    Ok(())
}
