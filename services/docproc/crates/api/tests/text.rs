//! `POST /v1/chunk` and `POST /v1/normalize-scan` (R15-06) through the HTTP layer: success
//! with a text-free manifest, reuse, validation, authorization, tenant isolation, the staged
//! input rules, and the executor without the text operations.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::sync::Arc;

use axum::http::StatusCode;
use common::*;
use docproc_api::executor::ServiceExecutor;
use docproc_api::text::TextOperation;
use docproc_core::Operation;
use docproc_telemetry::Metrics;
use docproc_text::{ChunkDocument, ScanDocument};
use serde_json::{json, Value};

const SECRET_TEXT: &str = "Confidential salary table for Jane";
const SSN: &str = "123-45-6789";

fn text_harness() -> Harness {
    let metrics = Metrics::new("test").unwrap();
    let executor =
        ServiceExecutor::new(None).with_text(Some(Arc::new(TextOperation::new(metrics.clone()))));
    assert!(executor.text_enabled());
    let mut h = harness(Arc::new(executor), &[]);
    h.state.metrics = metrics;
    stage(&h, ORG, &input_pages());
    stage(&h, OTHER_ORG, &input_pages());
    h
}

fn input_pages() -> Value {
    json!({"version": 1, "pages": [
        {"page_number": 2, "text": format!("# Payroll\n\n{SECRET_TEXT}.  SSN {SSN}, {SSN}, {SSN}.")},
        {"page_number": 1, "text": "Intro\u{0} page\t\twith  text that is long enough."},
    ]})
}

fn input_key(org: &str, op: Operation) -> String {
    format!(
        "{}/docproc/base/{}-rust-input.json",
        prefix(org),
        op.as_str()
    )
}

fn result_key(org: &str, op: Operation) -> String {
    format!("{}/docproc/base/{}-rust.json", prefix(org), op.as_str())
}

fn stage(h: &Harness, org: &str, pages: &Value) {
    for op in [Operation::Chunk, Operation::NormalizeScan] {
        h.store
            .insert(&input_key(org, op), pages.to_string().as_bytes());
    }
}

fn options(op: Operation) -> Value {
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

fn request(op: Operation, options: Value) -> Value {
    let mut request = body(ORG);
    request["object_key"] = json!(input_key(ORG, op));
    request["options"] = options;
    request
}

async fn call(h: &Harness, op: Operation, request: &Value) -> (StatusCode, Value) {
    let auth = token(&claims(op));
    let (status, value, _) = send(&h.state, post(op, Some(&auth), request)).await;
    (status, value)
}

#[tokio::test]
async fn normalize_scan_writes_the_result_and_returns_counts_only() {
    let h = text_harness();
    let op = Operation::NormalizeScan;
    let (status, value) = call(&h, op, &request(op, options(op))).await;
    assert_eq!(status, StatusCode::OK, "{value}");
    let manifest = &value["manifest"];
    assert_eq!(manifest["kind"], "normalize-scan");
    assert_eq!(manifest["reused"], false);
    assert_eq!(manifest["page_count"], 2);
    assert_eq!(manifest["stats"]["null_bytes_removed"], 1);
    assert_eq!(manifest["language"]["code"], "en");
    assert_eq!(
        manifest["dlp"]["findings"],
        json!([{"category": "ssn", "count": 3}])
    );
    for secret in [SECRET_TEXT, SSN] {
        assert!(!value.to_string().contains(secret));
    }
    let stored = h.store.object(&result_key(ORG, op)).unwrap();
    let document = ScanDocument::from_bytes(&stored).unwrap();
    assert_eq!(document.pages[0].page_number, 2);
    assert!(document.pages[0].text.contains(SECRET_TEXT));
    assert_eq!(manifest["result_bytes"], stored.len());
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains(
        "rudix_docproc_text_jobs_total{operation=\"normalize-scan\",outcome=\"computed\"} 1"
    ));
    assert!(metrics.contains("rudix_docproc_dlp_findings_total{category=\"ssn\"} 3"));
}

#[tokio::test]
async fn chunk_writes_the_chunks_and_returns_the_fingerprint() {
    let h = text_harness();
    let op = Operation::Chunk;
    let (status, value) = call(&h, op, &request(op, options(op))).await;
    assert_eq!(status, StatusCode::OK, "{value}");
    let manifest = &value["manifest"];
    assert_eq!(manifest["kind"], "chunk");
    assert_eq!(manifest["strategy"], "heading_aware");
    assert_eq!(manifest["encoding"], "cl100k_base");
    assert!(manifest["chunk_count"].as_u64().unwrap() >= 2);
    assert_eq!(
        manifest["fingerprint"]["counts"]["chunks"],
        manifest["chunk_count"]
    );
    assert!(!value.to_string().contains(SECRET_TEXT));
    let stored = h.store.object(&result_key(ORG, op)).unwrap();
    let document = ChunkDocument::from_bytes(&stored).unwrap();
    // Pages are ordered by number: the intro (page 1) comes first.
    assert_eq!(document.chunks[0].page_number, Some(1));
    assert_eq!(document.chunks[1].section_path.as_deref(), Some("Payroll"));
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("rudix_docproc_chunks_total{strategy=\"heading_aware\"}"));
}

#[tokio::test]
async fn a_retry_reuses_the_result_unless_input_or_options_changed() {
    let h = text_harness();
    for op in [Operation::Chunk, Operation::NormalizeScan] {
        let (_, first) = call(&h, op, &request(op, options(op))).await;
        let (status, again) = call(&h, op, &request(op, options(op))).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(again["manifest"]["reused"], true, "{op}");
        assert_eq!(
            again["manifest"]["result_sha256"],
            first["manifest"]["result_sha256"]
        );
        // New staged input: recomputed.
        h.store.insert(
            &input_key(ORG, op),
            json!({"version": 1, "pages": [{"page_number": 1, "text": "Other text here."}]})
                .to_string()
                .as_bytes(),
        );
        let (_, value) = call(&h, op, &request(op, options(op))).await;
        assert_eq!(value["manifest"]["reused"], false, "{op}");
        // A corrupt stored result is replaced.
        h.store.insert(&result_key(ORG, op), b"{not json");
        let (_, value) = call(&h, op, &request(op, options(op))).await;
        assert_eq!(value["manifest"]["reused"], false, "{op}");
    }
    let mut smaller = options(Operation::Chunk);
    smaller["chunk_size_tokens"] = json!(20);
    let (_, value) = call(&h, Operation::Chunk, &request(Operation::Chunk, smaller)).await;
    assert_eq!(value["manifest"]["reused"], false);
    let metrics = h.state.metrics.render().unwrap();
    assert!(
        metrics.contains("rudix_docproc_text_jobs_total{operation=\"chunk\",outcome=\"reused\"} 1")
    );
}

#[tokio::test]
async fn invalid_options_and_inputs_are_422_with_the_field_only() {
    let h = text_harness();
    let op = Operation::Chunk;
    for (name, bad, field) in [
        ("strategy", json!("hierarchical"), "options.strategy"),
        (
            "chunk_overlap_tokens",
            json!(40),
            "options.chunk_overlap_tokens",
        ),
        ("encoding", json!("leak-me-not"), "options.encoding"),
        (
            "result_key",
            json!(format!("{}.pdf", prefix(ORG))),
            "options.result_key",
        ),
        (
            "result_key",
            json!(format!("{}/docproc/../../x.json", prefix(ORG))),
            "options.result_key",
        ),
    ] {
        let mut bad_options = options(op);
        bad_options[name] = bad;
        let (status, value) = call(&h, op, &request(op, bad_options)).await;
        assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{name}");
        assert_eq!(value["error"]["field"], field, "{name}");
        assert!(!value.to_string().contains("leak-me-not"));
    }
    let scan = Operation::NormalizeScan;
    let mut bad = options(scan);
    bad["dlp"] = json!("yes");
    let (status, value) = call(&h, scan, &request(scan, bad)).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(value["error"]["field"], "options.dlp");
    // The upload itself, the result key, or a malformed input is never read as input.
    let pdf = format!("{}.pdf", prefix(ORG));
    for key in [pdf.clone(), result_key(ORG, scan)] {
        let mut req = request(scan, options(scan));
        req["object_key"] = json!(key);
        let (status, value) = call(&h, scan, &req).await;
        assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{key}");
        assert_eq!(value["error"]["field"], "object_key");
    }
    h.store.insert(&input_key(ORG, scan), b"{\"version\":1}");
    let (status, value) = call(&h, scan, &request(scan, options(scan))).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(value["error"]["field"], "object_key");
    // A missing staged input.
    let mut missing = request(scan, options(scan));
    missing["object_key"] = json!(format!("{}/docproc/base/absent.json", prefix(ORG)));
    let (status, value) = call(&h, scan, &missing).await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert_eq!(error_code(&value), "object_not_found");
    assert_eq!(h.store.object(&pdf).unwrap(), b"%PDF-own".to_vec());
}

#[tokio::test]
async fn another_organizations_input_or_result_is_refused() {
    let h = text_harness();
    for op in [Operation::Chunk, Operation::NormalizeScan] {
        // A request for the other organization with this organization's token.
        let mut other = body(OTHER_ORG);
        other["object_key"] = json!(input_key(OTHER_ORG, op));
        let mut other_options = options(op);
        other_options["result_key"] = json!(result_key(OTHER_ORG, op));
        other["options"] = other_options;
        let (status, value) = call(&h, op, &other).await;
        assert_eq!(status, StatusCode::FORBIDDEN, "{op}");
        assert_eq!(error_code(&value), "forbidden");
        // This organization's request naming the other organization's input or result.
        let mut cross_input = request(op, options(op));
        cross_input["object_key"] = json!(input_key(OTHER_ORG, op));
        let (status, _) = call(&h, op, &cross_input).await;
        assert!(status == StatusCode::FORBIDDEN || status == StatusCode::UNPROCESSABLE_ENTITY);
        let mut cross_result = options(op);
        cross_result["result_key"] = json!(result_key(OTHER_ORG, op));
        let (status, value) = call(&h, op, &request(op, cross_result)).await;
        assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{op}");
        assert_eq!(value["error"]["field"], "options.result_key");
        assert!(h.store.object(&result_key(OTHER_ORG, op)).is_none());
    }
}

#[tokio::test]
async fn a_token_for_another_operation_or_no_token_is_refused() {
    let h = text_harness();
    let op = Operation::Chunk;
    let auth = token(&claims(Operation::NormalizeScan));
    let (status, value, _) = send(&h.state, post(op, Some(&auth), &request(op, options(op)))).await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(error_code(&value), "forbidden");
    let (status, value, _) = send(&h.state, post(op, None, &request(op, options(op)))).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert_eq!(error_code(&value), "unauthorized");
}

#[tokio::test]
async fn without_the_text_operation_both_answer_not_implemented() {
    let executor = ServiceExecutor::new(None);
    assert!(!executor.text_enabled());
    let h = harness(Arc::new(executor), &[]);
    for op in [Operation::Chunk, Operation::NormalizeScan] {
        let (status, value) = call(&h, op, &request(op, options(op))).await;
        assert_eq!(status, StatusCode::NOT_IMPLEMENTED, "{op}");
        assert_eq!(error_code(&value), "not_implemented");
    }
}
