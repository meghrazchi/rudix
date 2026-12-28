//! Shared helpers of the API integration tests.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, dead_code)]

pub mod extract_fakes;
pub mod ocr_fakes;
pub mod text_fakes;

use std::sync::Arc;

use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use docproc_api::app::{router, AppState};
use docproc_api::build_state;
use docproc_api::config::Config;
use docproc_api::error::ApiError;
use docproc_api::executor::{Executor, JobContext, JobFuture};
use docproc_core::token::{sign, Claims};
use docproc_core::{ErrorCode, Operation};
use docproc_storage::{MemoryStore, ObjectStore};
use docproc_telemetry::Metrics;
use http_body_util::BodyExt;
use serde_json::{json, Value};
use tower::ServiceExt;

pub const SECRET: &str = "0123456789abcdef0123456789abcdef";
pub const PREVIOUS: &str = "ffffffffffffffffffffffffffffffffffff";
pub const ORG: &str = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f";
pub const OTHER_ORG: &str = "11111111-1111-4111-8111-111111111111";
pub const DOC: &str = "5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c";
pub const NOW: u64 = 1_700_000_000;

pub fn prefix(org: &str) -> String {
    format!("uploads/{org}/user/{DOC}")
}

pub fn config(overrides: &[(&'static str, &str)]) -> Config {
    let mut env: std::collections::HashMap<&'static str, String> = [
        ("DOCPROC_SHARED_SECRET", SECRET),
        ("DOCPROC_SHARED_SECRET_PREVIOUS", PREVIOUS),
        ("DOCPROC_S3_ENDPOINT", "http://seaweedfs:8333"),
        ("DOCPROC_S3_BUCKET", "documents"),
        ("DOCPROC_S3_ACCESS_KEY", "docproc"),
        ("DOCPROC_S3_SECRET_KEY", "docproc-secret-key"),
    ]
    .into_iter()
    .map(|(k, v)| (k, v.to_string()))
    .collect();
    for (name, value) in overrides {
        env.insert(name, value.to_string());
    }
    Config::from_lookup(&|name: &str| env.get(name).cloned()).unwrap()
}

pub struct Harness {
    pub state: AppState,
    pub store: Arc<MemoryStore>,
}

pub fn harness(executor: Arc<dyn Executor>, overrides: &[(&'static str, &str)]) -> Harness {
    let store = Arc::new(MemoryStore::new());
    store.insert(&format!("{}.pdf", prefix(ORG)), b"%PDF-own");
    store.insert(&format!("{}.pdf", prefix(OTHER_ORG)), b"%PDF-other-tenant");
    let mut state = build_state(
        &config(overrides),
        store.clone() as Arc<dyn ObjectStore>,
        executor,
        Metrics::new("test").unwrap(),
    );
    state.clock = Arc::new(|| NOW);
    Harness { state, store }
}

/// A fresh nonce per call: tokens are single use (R15-07), as the backend signs them.
pub fn nonce() -> String {
    static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let n = NEXT.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    format!("test-nonce-{n:016}")
}

pub fn claims(op: Operation) -> Claims {
    Claims {
        op,
        org: ORG.into(),
        doc: DOC.into(),
        prefix: prefix(ORG),
        iat: NOW - 10,
        exp: NOW + 110,
        nonce: nonce(),
    }
}

pub fn token(claims: &Claims) -> String {
    sign(claims, SECRET.as_bytes()).unwrap()
}

pub fn body(org: &str) -> Value {
    json!({
        "request_id": "req-42",
        "organization_id": org,
        "document_id": DOC,
        "object_key": format!("{}.pdf", prefix(org)),
        "options": {"languages": ["en"]},
    })
}

pub fn post(op: Operation, token: Option<&str>, body: &Value) -> Request<Body> {
    let mut builder = Request::post(op.path()).header(header::CONTENT_TYPE, "application/json");
    if let Some(token) = token {
        builder = builder.header(header::AUTHORIZATION, format!("Bearer {token}"));
    }
    builder.body(Body::from(body.to_string())).unwrap()
}

pub async fn send(
    state: &AppState,
    request: Request<Body>,
) -> (StatusCode, Value, axum::http::HeaderMap) {
    let response = router(state.clone()).oneshot(request).await.unwrap();
    let status = response.status();
    let headers = response.headers().clone();
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    let value = serde_json::from_slice(&bytes).unwrap_or(Value::Null);
    (status, value, headers)
}

pub fn error_code(value: &Value) -> &str {
    value["error"]["code"].as_str().unwrap_or("")
}

/// Reads the requested object through the scoped store and echoes its size; with option
/// `"probe"` it also tries to read the given key.
#[derive(Debug)]
pub struct ReadingExecutor;

impl Executor for ReadingExecutor {
    fn execute(&self, context: JobContext) -> JobFuture {
        Box::pin(async move {
            let own = context
                .store
                .get(&context.request.object_key)
                .await
                .map_err(|_| ApiError::new(ErrorCode::StorageUnavailable))?;
            let probe = match context.request.options.get("probe").and_then(Value::as_str) {
                Some(key) => Some(context.store.get(key).await.is_ok()),
                None => None,
            };
            Ok(json!({
                "bytes": own.len(),
                "probe_read": probe,
                "operation": context.operation.as_str(),
                "max_pages": context.limits.max_pages,
            }))
        })
    }
}
