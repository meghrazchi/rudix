//! The seam between the HTTP layer and the operations.
//!
//! The API authenticates, validates, scopes, and limits a request, then hands an
//! [`Executor`] a [`JobContext`]. R15-02 ships [`NotImplementedExecutor`], which answers
//! `501 not_implemented` for every operation, so the backend client (R15-03) can be built and
//! its fallback tested before any operation exists. R15-04 to R15-06 add real executors.

use std::fmt;
use std::future::Future;
use std::pin::Pin;

use docproc_core::{ErrorCode, Limits, Operation, ValidatedRequest};
use docproc_storage::ScopedStore;
use serde_json::Value;

use crate::error::ApiError;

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
