//! `POST /v1/chunk` and `POST /v1/normalize-scan` (R15-06): read the pages the worker staged
//! below `<prefix>/docproc/` (the request's `object_key`), run the text stage on a blocking
//! thread, write the result (text included) to `options.result_key`, and return the manifest
//! (no text).
//!
//! Idempotent as the other operations: a stored result of the same staged input and options
//! is returned as is (`reused: true`). The input must be a staged `.json` object below
//! `<prefix>/docproc/` (never the upload) and differ from the result key, which sits below
//! `<prefix>/docproc/` too, so a result can never replace the upload or its own input.

use std::time::Instant;

use docproc_core::ocr::options::hex;
use docproc_core::scope::key_within_prefix;
use docproc_core::{ErrorCode, Limits, Operation};
use docproc_storage::ScopedStore;
use docproc_telemetry::Metrics;
use docproc_text::chunk::options::parse as parse_chunk_options;
use docproc_text::document::input_key_allowed;
use docproc_text::{
    chunk_pages, dlp, normalize_scan, ChunkDocument, ChunkInfo, ScanDocument, ScanOptions,
    TextInput,
};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::error::ApiError;
use crate::executor::JobContext;
use crate::ocr::{millis, storage_error};

/// The text operations. They need no native library, so they are always available.
#[derive(Debug)]
pub struct TextOperation {
    metrics: Metrics,
}

/// Bytes a text job may hold per byte of staged input: the parsed pages, the normalized
/// copy, chunk texts with their overlap, token IDs (up to two machine words per four input
/// bytes), and the serialized result (R15-07). An input whose estimate exceeds
/// `DOCPROC_MAX_JOB_MEMORY_BYTES` is refused with `payload_too_large` before it is parsed;
/// the backend then runs the stage in Python. With the defaults (25 MiB files, 1 GiB per
/// job) every input the store accepts fits.
pub const TEXT_MEMORY_FACTOR: u64 = 8;

/// Whether a staged input of `bytes` fits the job memory budget.
pub fn fits_memory_budget(bytes: usize, max_job_memory_bytes: u64) -> bool {
    u64::try_from(bytes)
        .unwrap_or(u64::MAX)
        .saturating_mul(TEXT_MEMORY_FACTOR)
        <= max_job_memory_bytes
}

/// The staged input, its SHA-256, and the parsed pages.
struct Staged {
    sha256: String,
    input: TextInput,
}

impl TextOperation {
    /// An operation recording to `metrics`.
    pub fn new(metrics: Metrics) -> TextOperation {
        TextOperation { metrics }
    }

    /// Runs one `/v1/chunk` or `/v1/normalize-scan` job.
    pub async fn run(&self, context: JobContext) -> Result<Value, ApiError> {
        match context.operation {
            Operation::Chunk => self.chunk(context).await,
            _ => self.scan(context).await,
        }
    }

    fn record(&self, operation: Operation, outcome: &str) {
        self.metrics
            .text_jobs
            .with_label_values(&[operation.as_str(), outcome])
            .inc();
    }

    async fn chunk(&self, context: JobContext) -> Result<Value, ApiError> {
        let JobContext {
            request,
            store,
            slot,
            limits,
            ..
        } = context;
        let fail = |code: ErrorCode| ApiError::new(code).with_request_id(&request.request_id);
        let (options, result_key) = parse_chunk_options(&request.options, store.prefix())
            .map_err(|error| fail(ErrorCode::InvalidRequest).with_field(error.field()))?;
        let staged = read_input(&store, &request.object_key, &result_key, &limits)
            .await
            .map_err(|(code, field)| with_field(fail(code), field))?;
        let digest = options.digest();
        if let Some(bytes) = stored(&store, &result_key).await {
            if let Some(document) = ChunkDocument::from_bytes(&bytes)
                .filter(|d| d.source_sha256 == staged.sha256 && d.options_digest == digest)
            {
                self.record(Operation::Chunk, "reused");
                return Ok(document.manifest(&result_key, &bytes, true));
            }
        }
        let started = Instant::now();
        let input = staged.input;
        let chunks = tokio::task::spawn_blocking(move || {
            let _slot = slot;
            chunk_pages(&input.pages, &options)
        })
        .await
        .map_err(|_| fail(ErrorCode::Internal))?;
        self.metrics
            .chunks
            .with_label_values(&[options.strategy.as_str()])
            .inc_by(u64::try_from(chunks.len()).unwrap_or(u64::MAX));
        let document = ChunkDocument::new(
            chunks,
            ChunkInfo {
                strategy: options.strategy.as_str().to_string(),
                encoding: options.tokenizer.name().to_string(),
                duration_ms: millis(started.elapsed()),
                source_sha256: staged.sha256,
                options_digest: digest,
            },
        );
        let bytes = document.to_bytes();
        store
            .put(&result_key, bytes.clone(), "application/json")
            .await
            .map_err(|error| fail(storage_error(error)))?;
        self.record(Operation::Chunk, "computed");
        tracing::info!(
            request_id = %request.request_id,
            organization_id = %request.organization_id,
            document_id = %request.document_id,
            strategy = options.strategy.as_str(),
            chunks = document.chunks.len(),
            duration_ms = document.duration_ms,
            "chunk finished"
        );
        Ok(document.manifest(&result_key, &bytes, false))
    }

    async fn scan(&self, context: JobContext) -> Result<Value, ApiError> {
        let JobContext {
            request,
            store,
            slot,
            limits,
            ..
        } = context;
        let fail = |code: ErrorCode| ApiError::new(code).with_request_id(&request.request_id);
        let (options, result_key) = ScanOptions::parse(&request.options, store.prefix())
            .map_err(|error| fail(ErrorCode::InvalidRequest).with_field(error.field()))?;
        if options.dlp && !dlp::available() {
            return Err(fail(ErrorCode::Internal));
        }
        let staged = read_input(&store, &request.object_key, &result_key, &limits)
            .await
            .map_err(|(code, field)| with_field(fail(code), field))?;
        let digest = options.digest();
        if let Some(bytes) = stored(&store, &result_key).await {
            if let Some(document) = ScanDocument::from_bytes(&bytes)
                .filter(|d| d.source_sha256 == staged.sha256 && d.options_digest == digest)
            {
                self.record(Operation::NormalizeScan, "reused");
                return Ok(document.manifest(&result_key, &bytes, true));
            }
        }
        let started = Instant::now();
        let input = staged.input;
        let scan = tokio::task::spawn_blocking(move || {
            let _slot = slot;
            normalize_scan(&input.pages, options)
        })
        .await
        .map_err(|_| fail(ErrorCode::Internal))?;
        for finding in scan.dlp.iter().flat_map(|d| d.findings.iter()) {
            self.metrics
                .dlp_findings
                .with_label_values(&[finding.category.as_str()])
                .inc_by(finding.count);
        }
        let document = ScanDocument::new(scan, millis(started.elapsed()), staged.sha256, digest);
        let bytes = document.to_bytes();
        store
            .put(&result_key, bytes.clone(), "application/json")
            .await
            .map_err(|error| fail(storage_error(error)))?;
        self.record(Operation::NormalizeScan, "computed");
        tracing::info!(
            request_id = %request.request_id,
            organization_id = %request.organization_id,
            document_id = %request.document_id,
            pages = document.pages.len(),
            dlp_findings = document.dlp.as_ref().map_or(0, |d| d.total_findings),
            duration_ms = document.duration_ms,
            "normalize-scan finished"
        );
        Ok(document.manifest(&result_key, &bytes, false))
    }
}

fn with_field(error: ApiError, field: Option<&'static str>) -> ApiError {
    match field {
        Some(field) => error.with_field(field),
        None => error,
    }
}

/// Reads and parses the staged input. Errors carry the code and, for a refused key or a
/// malformed input, the field to name.
async fn read_input(
    store: &ScopedStore,
    object_key: &str,
    result_key: &str,
    limits: &Limits,
) -> Result<Staged, (ErrorCode, Option<&'static str>)> {
    // Already below `<prefix>/docproc/`; this refuses a non-canonical key (`..`).
    key_within_prefix(result_key, store.prefix())
        .map_err(|_| (ErrorCode::InvalidRequest, Some("options.result_key")))?;
    if !input_key_allowed(object_key, store.prefix(), result_key) {
        return Err((ErrorCode::InvalidRequest, Some("object_key")));
    }
    let bytes = store
        .get(object_key)
        .await
        .map_err(|error| (storage_error(error), None))?;
    if !fits_memory_budget(bytes.len(), limits.max_job_memory_bytes) {
        return Err((ErrorCode::PayloadTooLarge, None));
    }
    let sha256 = hex(&Sha256::digest(&bytes));
    let input =
        TextInput::from_bytes(&bytes).ok_or((ErrorCode::InvalidRequest, Some("object_key")))?;
    Ok(Staged { sha256, input })
}

/// A stored result at `key`, if any (anything unreadable is recomputed).
async fn stored(store: &ScopedStore, key: &str) -> Option<Vec<u8>> {
    store.get(key).await.ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_memory_budget_scales_with_the_input() {
        assert!(fits_memory_budget(0, 1));
        assert!(fits_memory_budget(128, 1024));
        assert!(!fits_memory_budget(129, 1024));
        assert!(!fits_memory_budget(usize::MAX, u64::MAX - 1));
        // The defaults admit every input the store accepts.
        let defaults = Limits::default();
        let max_file = usize::try_from(defaults.max_file_bytes).unwrap_or(usize::MAX);
        assert!(fits_memory_budget(max_file, defaults.max_job_memory_bytes));
    }
}
