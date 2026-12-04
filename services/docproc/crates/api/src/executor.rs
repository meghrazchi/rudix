//! The seam between the HTTP layer and the operations.
//!
//! The API authenticates, validates, scopes, and limits a request, then hands an
//! [`Executor`] a [`JobContext`]. R15-02 ships [`NotImplementedExecutor`], which answers
//! `501 not_implemented` for every operation, so the backend client (R15-03) can be built and
//! its fallback tested before any operation exists. [`ServiceExecutor`] runs the operations
//! this build has (OCR from R15-04, PDF extraction from R15-05) and answers
//! `not_implemented` for the rest.

use std::fmt;
use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;

use docproc_core::{ErrorCode, Limits, Operation, ValidatedRequest};
use docproc_storage::ScopedStore;
use serde_json::Value;

use crate::error::ApiError;
use crate::extract::ExtractOperation;
use crate::limiter::JobSlot;
use crate::ocr::OcrOperation;
use crate::text::TextOperation;

/// A boxed, sendable, owned future (it is spawned on the runtime).
pub type JobFuture = Pin<Box<dyn Future<Output = Result<Value, ApiError>> + Send + 'static>>;

/// Everything one job may use. The store only reaches the signed prefix.
#[derive(Clone, Debug)]
pub struct JobContext {
    /// The operation being run.
    pub operation: Operation,
    /// The validated request.
    pub request: ValidatedRequest,
    /// Storage limited to the token's prefix and the file size limit.
    pub store: ScopedStore,
    /// Limits the operation must enforce itself (pages, pixels, decompression, memory).
    pub limits: Limits,
    /// The job's slot. The slot is freed when the last clone drops, so CPU work handed to a
    /// blocking thread keeps a clone until it ends, even after the request stopped waiting.
    pub slot: Option<Arc<JobSlot>>,
}

/// Runs operations. The returned JSON value is the result manifest.
pub trait Executor: Send + Sync + fmt::Debug {
    /// Runs one job. Panics are caught by the API and reported as `internal`.
    fn execute(&self, context: JobContext) -> JobFuture;
}

/// Answers `not_implemented` for every operation (R15-02 skeleton).
#[derive(Clone, Copy, Debug, Default)]
pub struct NotImplementedExecutor;

impl Executor for NotImplementedExecutor {
    fn execute(&self, context: JobContext) -> JobFuture {
        let request_id = context.request.request_id;
        Box::pin(async move {
            Err(ApiError::new(ErrorCode::NotImplemented).with_request_id(&request_id))
        })
    }
}

/// The service's executor: OCR when the engine is available (PDFium bound, Tesseract with at
/// least one language), PDF extraction when PDFium is bound, chunking and normalize-scan
/// when the text operation is set (R15-06; always in the service), `not_implemented`
/// otherwise.
#[derive(Clone, Debug, Default)]
pub struct ServiceExecutor {
    ocr: Option<Arc<OcrOperation>>,
    extract: Option<Arc<ExtractOperation>>,
    text: Option<Arc<TextOperation>>,
}

impl ServiceExecutor {
    /// An executor with the given OCR operation (`None`: OCR is off).
    pub fn new(ocr: Option<Arc<OcrOperation>>) -> ServiceExecutor {
        ServiceExecutor {
            ocr,
            extract: None,
            text: None,
        }
    }

    /// The same executor with the given extraction operation (`None`: extraction is off).
    pub fn with_extract(mut self, extract: Option<Arc<ExtractOperation>>) -> ServiceExecutor {
        self.extract = extract;
        self
    }

    /// The same executor with the text operations (`None`: `/v1/chunk` and
    /// `/v1/normalize-scan` answer `not_implemented`).
    pub fn with_text(mut self, text: Option<Arc<TextOperation>>) -> ServiceExecutor {
        self.text = text;
        self
    }

    /// Whether `/v1/chunk` and `/v1/normalize-scan` run.
    pub fn text_enabled(&self) -> bool {
        self.text.is_some()
    }

    /// Whether `/v1/ocr` runs.
    pub fn ocr_enabled(&self) -> bool {
        self.ocr.is_some()
    }

    /// Whether `/v1/extract` runs.
    pub fn extract_enabled(&self) -> bool {
        self.extract.is_some()
    }
}

impl Executor for ServiceExecutor {
    fn execute(&self, context: JobContext) -> JobFuture {
        match (context.operation, &self.ocr, &self.extract) {
            (Operation::Ocr, Some(ocr), _) => {
                let ocr = ocr.clone();
                Box::pin(async move { ocr.run(context).await })
            }
            (Operation::Extract, _, Some(extract)) => {
                let extract = extract.clone();
                Box::pin(async move { extract.run(context).await })
            }
            (Operation::Chunk | Operation::NormalizeScan, _, _) => match &self.text {
                Some(text) => {
                    let text = text.clone();
                    Box::pin(async move { text.run(context).await })
                }
                None => NotImplementedExecutor.execute(context),
            },
            _ => NotImplementedExecutor.execute(context),
        }
    }
}
