//! `POST /v1/extract` (R15-05): reads the PDF through the scoped store, reads and analyses
//! its pages in a worker process (`DOCPROC_ISOLATE_PDFIUM`, [`crate::worker`]) or on a
//! blocking thread, writes the result (block and table text included) to
//! `options.result_key`, and returns the manifest (no text).
//!
//! Idempotent as `/v1/ocr`: a stored result for the same source bytes and options is
//! returned as is (`reused: true`) unless a page of it was cut short by cancellation. The
//! result key must sit below `<prefix>/docproc/`, so a result can never replace the upload.
//!
//! An encrypted PDF answers `pdf_encrypted`, one PDFium cannot open `pdf_malformed`; both are
//! final for this service (the backend maps the first to `PDF_ENCRYPTED` and retries the
//! second on the Python path). A document the analysis is not sure about is still answered:
//! the manifest's `route` names the reasons and the backend extracts it with Python. A
//! document longer than `DOCPROC_MAX_PAGES` when the request asked for more routes on
//! `page_limit` without any page being read (the backend would discard them).

use std::sync::atomic::AtomicBool;
use std::sync::Arc;
use std::time::Instant;

use docproc_core::extract::{DocumentInfo, ExtractDocument, ExtractOptions};
use docproc_core::ocr::options::hex;
use docproc_core::scope::key_within_prefix;
use docproc_core::sniff::has_pdf_header;
use docproc_core::ErrorCode;
use docproc_pdf::{ExtractEngine, ExtractJob, OpenError};
use docproc_storage::ScopedStore;
use docproc_telemetry::Metrics;
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::error::ApiError;
use crate::executor::JobContext;
use crate::ocr::{millis, storage_error, CancelOnDrop};
use crate::worker::{extract_in_worker, response_cap, WorkerRunner};

/// The extraction operation: engine, metrics, and the worker runner when PDFium is isolated.
#[derive(Debug)]
pub struct ExtractOperation {
    engine: Arc<ExtractEngine>,
    metrics: Metrics,
    worker: Option<Arc<WorkerRunner>>,
}

/// The error code of a document that cannot be opened.
pub fn open_error(error: OpenError) -> ErrorCode {
    match error {
        OpenError::Encrypted => ErrorCode::PdfEncrypted,
        OpenError::Malformed => ErrorCode::PdfMalformed,
    }
}

impl ExtractOperation {
    /// An operation over `engine`.
    pub fn new(engine: Arc<ExtractEngine>, metrics: Metrics) -> ExtractOperation {
        ExtractOperation {
            engine,
            metrics,
            worker: None,
        }
    }

    /// Runs the PDFium part of each job in a worker process started by `worker` (`None`:
    /// in process).
    pub fn with_worker(mut self, worker: Option<Arc<WorkerRunner>>) -> ExtractOperation {
        self.worker = worker;
        self
    }

    /// Runs one `/v1/extract` job.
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
        let options = ExtractOptions::parse(&request.options, &limits, store.prefix())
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
        if let Some(manifest) = stored(&store, &options.result_key, &source_sha256, &digest).await {
            self.metrics.extract_reused.inc();
            return Ok(manifest);
        }
        let job = ExtractJob {
            max_pages: options.max_pages,
            requested_max_pages: options.requested_max_pages,
            page: options.page,
        };
        let started = Instant::now();
        // Bytes without a PDF header never reach PDFium: the in-process path answers them
        // before opening anything, exactly as with isolation off, so no worker is started.
        let worker = self.worker.as_ref().filter(|_| has_pdf_header(&source));
        let run = if let Some(worker) = worker {
            let cap = response_cap(limits.max_job_memory_bytes);
            extract_in_worker(worker, &job, &source, cap, slot)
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
            .map_err(|error| fail(open_error(error)))?
        };
        let document = ExtractDocument::new(
            run.pages,
            DocumentInfo {
                page_count: run.page_count,
                max_pages: options.max_pages,
                requested_max_pages: options.requested_max_pages,
                duration_ms: millis(started.elapsed()),
                source_sha256,
                options_digest: digest,
            },
        );
        self.record(&document);
        let bytes = document.to_bytes();
        store
            .put(&options.result_key, bytes.clone(), "application/json")
            .await
            .map_err(|error| fail(storage_error(error)))?;
        tracing::info!(
            request_id = %request_id,
            organization_id = %request.organization_id,
            document_id = %request.document_id,
            page_count = document.page_count,
            pages = document.pages.len(),
            tables = document.pages.iter().map(|p| p.tables.len()).sum::<usize>(),
            routed = !document.route.is_empty(),
            duration_ms = document.duration_ms,
            "extract finished"
        );
        Ok(document.manifest(&options.result_key, &bytes, false))
    }

    fn record(&self, document: &ExtractDocument) {
        for page in &document.pages {
            let outcome = page.warning.as_deref().unwrap_or("completed");
            self.metrics
                .extract_pages
                .with_label_values(&[outcome])
                .inc();
            for table in &page.tables {
                self.metrics
                    .extract_tables
                    .with_label_values(&[table.detector.as_str()])
                    .inc();
            }
        }
        for reason in &document.route {
            self.metrics
                .extract_routes
                .with_label_values(&[reason.as_str()])
                .inc();
        }
    }
}

/// The manifest of a stored result of the same source and options, if any. Anything
/// unreadable, or cut short by cancellation, is ignored and recomputed.
async fn stored(
    store: &ScopedStore,
    key: &str,
    source_sha256: &str,
    digest: &str,
) -> Option<Value> {
    let bytes = store.get(key).await.ok()?;
    let document = ExtractDocument::from_bytes(&bytes)?;
    (document.source_sha256 == source_sha256
        && document.options_digest == digest
        && document.reusable())
    .then(|| document.manifest(key, &bytes, true))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn open_errors_map_to_codes() {
        assert_eq!(open_error(OpenError::Encrypted), ErrorCode::PdfEncrypted);
        assert_eq!(open_error(OpenError::Malformed), ErrorCode::PdfMalformed);
    }
}
