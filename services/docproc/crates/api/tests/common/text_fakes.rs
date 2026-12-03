//! Text operation helpers (R15-06): a harness with `TextOperation`, staged input pages for
//! both organizations, and the request, key, and option builders of `/v1/chunk` and
//! `/v1/normalize-scan`.
#![allow(clippy::unwrap_used, dead_code)]

use std::sync::Arc;

use axum::http::StatusCode;
use docproc_api::executor::ServiceExecutor;
use docproc_api::text::TextOperation;
use docproc_core::Operation;
use docproc_telemetry::Metrics;
use serde_json::{json, Value};

use super::*;

pub const SECRET_TEXT: &str = "Confidential salary table for Jane";
pub const SSN: &str = "123-45-6789";

pub fn text_harness() -> Harness {
    text_harness_with(&[])
}

/// A text harness with settings overrides (limits).
pub fn text_harness_with(overrides: &[(&'static str, &str)]) -> Harness {
    let metrics = Metrics::new("test").unwrap();
    let executor =
        ServiceExecutor::new(None).with_text(Some(Arc::new(TextOperation::new(metrics.clone()))));
    assert!(executor.text_enabled());
    let mut h = harness(Arc::new(executor), overrides);
    h.state.metrics = metrics;
    stage(&h, ORG, &input_pages());
    stage(&h, OTHER_ORG, &input_pages());
    h
}

pub fn input_pages() -> Value {
    json!({"version": 1, "pages": [
        {"page_number": 2, "text": format!("# Payroll\n\n{SECRET_TEXT}.  SSN {SSN}, {SSN}, {SSN}.")},
        {"page_number": 1, "text": "Intro\u{0} page\t\twith  text that is long enough."},
    ]})
}

pub fn input_key(org: &str, op: Operation) -> String {
    format!(
        "{}/docproc/base/{}-rust-input.json",
        prefix(org),
        op.as_str()
    )
}

pub fn result_key(org: &str, op: Operation) -> String {
    format!("{}/docproc/base/{}-rust.json", prefix(org), op.as_str())
}

pub fn stage(h: &Harness, org: &str, pages: &Value) {
    for op in [Operation::Chunk, Operation::NormalizeScan] {
        h.store
            .insert(&input_key(org, op), pages.to_string().as_bytes());
    }
}

pub fn options(op: Operation) -> Value {
    match op {
        Operation::Chunk => json!({
            "strategy": "heading_aware",
            "chunk_size_tokens": 40,
            "chunk_overlap_tokens": 8,
            "min_tokens": 5,
            "encoding": "cl100k_base",
            "result_key": result_key(ORG, op),
        }),
        _ => json!({"result_key": result_key(ORG, op)}),
    }
}

pub fn request(op: Operation, options: Value) -> Value {
    let mut request = body(ORG);
    request["object_key"] = json!(input_key(ORG, op));
    request["options"] = options;
    request
}

pub async fn call(h: &Harness, op: Operation, request: &Value) -> (StatusCode, Value) {
    let auth = token(&claims(op));
    let (status, value, _) = send(&h.state, post(op, Some(&auth), request)).await;
    (status, value)
}
