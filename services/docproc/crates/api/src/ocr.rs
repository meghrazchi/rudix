//! `POST /v1/ocr` (R15-04): reads the PDF through the scoped store, runs the page pipeline
//! in a worker process (`DOCPROC_ISOLATE_PDFIUM`, [`crate::worker`]) or on a blocking
//! thread, writes the result (page text included) to `options.result_key`, and
//! returns the manifest (no text).
//!
//! Idempotent: a stored result for the same source bytes and options is returned as is
//! (`reused: true`), so a retried call or a redelivered task never runs OCR twice, unless a
//! page of it failed for a transient reason (`page_timeout`, `recognize_failed`,
//! `cancelled`) or hit the pixel limit (`page_too_large`; the limit is not part of the
//! options digest): such a result is recomputed. The result key must sit below
//! `<prefix>/docproc/`, so a result can never replace the upload.
//!
//! The job slot moves into the blocking thread with the work: when the request times out,
//! the slot is freed only once the pages already in flight have finished, so the
//! `max_concurrent_jobs` x `max_job_memory_bytes` cap holds for abandoned jobs too. With a
//! worker process the slot is freed once the killed worker has exited. A worker that dies
//! or answers nothing valid fails the request with `pdf_malformed` (nothing is stored; the
//! backend falls back to the Python path).

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use docproc_core::ocr::options::hex;
use docproc_core::ocr::{OcrDocument, OcrOptions, PageStatus};
use docproc_core::scope::key_within_prefix;
use docproc_core::sniff::has_pdf_header;
use docproc_core::ErrorCode;
use docproc_ocr::engine::pages_in_flight;
use docproc_ocr::{OcrEngine, OcrJob};
use docproc_storage::StorageError;
use docproc_telemetry::Metrics;
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::error::ApiError;
use crate::executor::JobContext;
use crate::worker::{ocr_in_worker, response_cap, WorkerRunner};

/// The OCR operation: engine, the languages a request may use, metrics, and the worker
/// runner when PDFium is isolated.
#[derive(Debug)]
pub struct OcrOperation {
    engine: Arc<OcrEngine>,
    languages: Vec<String>,
    metrics: Metrics,
    worker: Option<Arc<WorkerRunner>>,
    threads: usize,
}

/// Sets the job's cancellation flag when the request stops waiting (timeout, client gone),
/// so the page pipeline starts no further page.
pub(crate) struct CancelOnDrop(pub(crate) Arc<AtomicBool>);

impl Drop for CancelOnDrop {
    fn drop(&mut self) {
        self.0.store(true, Ordering::SeqCst);
    }
}

/// Maps a storage failure to the API error the client acts on.
pub fn storage_error(error: StorageError) -> ErrorCode {
    match error {
        StorageError::NotFound => ErrorCode::ObjectNotFound,
        StorageError::TooLarge => ErrorCode::PayloadTooLarge,
        StorageError::OutOfScope(_) => ErrorCode::Forbidden,
        StorageError::Unavailable => ErrorCode::StorageUnavailable,
    }
}

pub(crate) fn millis(elapsed: Duration) -> u64 {
    u64::try_from(elapsed.as_millis()).unwrap_or(u64::MAX)
}

impl OcrOperation {
    /// An operation over `engine` accepting the Tesseract `languages`.
    pub fn new(engine: Arc<OcrEngine>, languages: Vec<String>, metrics: Metrics) -> OcrOperation {
        let engine_threads = engine.threads();
        OcrOperation {
            engine,
            languages,
            metrics,
            worker: None,
            threads: engine_threads,
        }
    }

    /// Runs rendering and recognition of each job in a worker process started by `worker`
    /// (`None`: in process).
    pub fn with_worker(mut self, worker: Option<Arc<WorkerRunner>>) -> OcrOperation {
        self.worker = worker;
        self
    }

    /// The recognition pool size a job is planned for (the worker's, when isolated; the
    /// in-process pool's by default).
    pub fn with_threads(mut self, threads: usize) -> OcrOperation {
        self.threads = threads.max(1);
        self
    }

    /// Runs one `/v1/ocr` job.
    pub async fn run(&self, context: JobContext) -> Result<Value, ApiError> {
        let JobContext {
            request,
            store,
            limits,
            slot,
            ..
        } = context;
        let request_id = request.request_id.clone();
        let fail = |code: ErrorCode| ApiError::new(code).with_request_id(&request_id);
        let options = OcrOptions::parse(&request.options, &limits, &self.languages, store.prefix())
            .map_err(|error| fail(ErrorCode::InvalidRequest).with_field(error.field()))?;
        // Already below `<prefix>/docproc/`; this refuses a non-canonical key (`..`).
        key_within_prefix(&options.result_key, store.prefix())
            .map_err(|_| fail(ErrorCode::InvalidRequest).with_field("options.result_key"))?;
        let source = store
            .get(&request.object_key)
            .await
            .map_err(|error| fail(storage_error(error)))?;
        let source_sha256 = hex(&Sha256::digest(&source));
        let digest = options.digest();
        if let Some(manifest) = self
            .stored(&store, &options.result_key, &source_sha256, &digest)
            .await
        {
            self.metrics.ocr_reused.inc();
            return Ok(manifest);
        }
        let job = OcrJob {
            pages: options.pages.clone(),
            languages: options.tesseract_languages(),
            dpi: options.dpi,
            page_timeout: Duration::from_millis(options.page_timeout_ms),
            max_page_pixels: limits.max_page_pixels,
            max_in_flight: pages_in_flight(
                limits.max_job_memory_bytes,
                limits.max_page_pixels,
                self.threads,
            ),
        };
        let started = Instant::now();
        // Bytes without a PDF header never reach PDFium: the in-process path answers them
        // before opening anything, exactly as with isolation off, so no worker is started.
        let worker = self.worker.as_ref().filter(|_| has_pdf_header(&source));
        let pages = if let Some(worker) = worker {
            let cap = response_cap(limits.max_job_memory_bytes);
            ocr_in_worker(worker, &job, &source, cap, slot)
                .await
                .map_err(fail)?
        } else {
            let cancel = Arc::new(AtomicBool::new(false));
            let _cancel_on_drop = CancelOnDrop(cancel.clone());
            let engine = self.engine.clone();
            tokio::task::spawn_blocking(move || {
                let _slot = slot;
                engine.run(&source, &job, &cancel)
            })
            .await
            .map_err(|_| fail(ErrorCode::Internal))?
        };
        for page in &pages {
            let outcome = page.warning.map_or("completed", |warning| warning.as_str());
            self.metrics.ocr_pages.with_label_values(&[outcome]).inc();
            self.metrics
                .ocr_page_duration
                .observe(page.duration_ms as f64 / 1000.0);
        }
        let document = OcrDocument::new(
            pages,
            options.languages.clone(),
            options.dpi,
            millis(started.elapsed()),
            source_sha256,
            digest,
        );
        let bytes = document.to_bytes();
        store
            .put(&options.result_key, bytes.clone(), "application/json")
            .await
            .map_err(|error| fail(storage_error(error)))?;
        let completed = document
            .pages
            .iter()
            .filter(|page| page.status == PageStatus::Completed)
            .count();
        tracing::info!(
            request_id = %request_id,
            organization_id = %request.organization_id,
            document_id = %request.document_id,
            pages = document.pages.len(),
            pages_completed = completed,
            duration_ms = document.duration_ms,
            "ocr finished"
        );
        Ok(document.manifest(&options.result_key, &bytes, false))
    }

    /// The manifest of a stored result of the same source and options, if any. Anything
    /// unreadable, or with a transiently failed or too large page, is ignored and recomputed.
    async fn stored(
        &self,
        store: &docproc_storage::ScopedStore,
        key: &str,
        source_sha256: &str,
        digest: &str,
    ) -> Option<Value> {
        let bytes = store.get(key).await.ok()?;
        let document = OcrDocument::from_bytes(&bytes)?;
        (document.source_sha256 == source_sha256
            && document.options_digest == digest
            && document.reusable())
        .then(|| document.manifest(key, &bytes, true))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use docproc_core::scope::ScopeError;

    #[test]
    fn storage_errors_map_to_codes() {
        assert_eq!(
            storage_error(StorageError::NotFound),
            ErrorCode::ObjectNotFound
        );
        assert_eq!(
            storage_error(StorageError::TooLarge),
            ErrorCode::PayloadTooLarge
        );
        assert_eq!(
            storage_error(StorageError::OutOfScope(ScopeError::OutsidePrefix)),
            ErrorCode::Forbidden
        );
        assert_eq!(
            storage_error(StorageError::Unavailable),
            ErrorCode::StorageUnavailable
        );
        assert_eq!(millis(Duration::from_millis(3)), 3);
    }
}
