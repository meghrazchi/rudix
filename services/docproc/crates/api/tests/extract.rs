//! `POST /v1/extract` (R15-05) through the HTTP layer, with a fake PDF source. Success,
//! reuse, validation, authorization, tenant isolation, typed open errors, routing,
//! cancellation, and the extraction-off fallback.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::Duration;

use axum::http::StatusCode;
use common::extract_fakes::*;
use common::*;
use docproc_api::build_extract;
use docproc_api::executor::ServiceExecutor;
use docproc_core::extract::ExtractDocument;
use docproc_core::Operation;
use docproc_telemetry::Metrics;
use serde_json::json;

#[tokio::test]
async fn extract_writes_the_result_and_returns_a_text_free_manifest() {
    let source = Arc::new(FakePdf::default());
    let h = extract_harness(source.clone(), &[]);
    let (status, value) = call(&h, &extract_body(options())).await;
    assert_eq!(status, StatusCode::OK, "{value}");
    let manifest = &value["manifest"];
    assert_eq!(manifest["kind"], "extract");
    assert_eq!(manifest["engine"], "docproc");
    assert_eq!(manifest["reused"], false);
    assert_eq!(manifest["page_count"], 3);
    assert_eq!(manifest["route"], json!([]));
    assert_eq!(manifest["totals"]["tables"], 1);
    assert_eq!(manifest["result_key"], result_key(ORG));
    assert_eq!(manifest["pages"][2]["requires_ocr"], true);
    assert_eq!(manifest["fingerprint"]["counts"]["pages"], 3);
    for secret in [TABLE_TEXT, PARAGRAPH] {
        assert!(!value.to_string().contains(secret));
    }
    assert_eq!(source.reads.load(Ordering::SeqCst), 3);
    // The result object holds the text, under the document's docproc folder.
    let stored = h.store.object(&result_key(ORG)).unwrap();
    let document = ExtractDocument::from_bytes(&stored).unwrap();
    assert_eq!(document.pages[0].tables[0].rows[0][0], TABLE_TEXT);
    assert!(document.pages[1]
        .section_text()
        .contains("Quarterly figures"));
    assert_eq!(manifest["result_bytes"], stored.len());
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("rudix_docproc_extract_pages_total{outcome=\"completed\"} 3"));
    assert!(metrics.contains("rudix_docproc_extract_tables_total{detector=\"ruled\"} 1"));
}

#[tokio::test]
async fn a_retry_reuses_the_stored_result_unless_source_or_options_changed() {
    let source = Arc::new(FakePdf::default());
    let h = extract_harness(source.clone(), &[]);
    let (_, first) = call(&h, &extract_body(options())).await;
    let (status, again) = call(&h, &extract_body(options())).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(again["manifest"]["reused"], true);
    assert_eq!(
        again["manifest"]["result_sha256"],
        first["manifest"]["result_sha256"]
    );
    assert_eq!(source.reads.load(Ordering::SeqCst), 3);
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("rudix_docproc_extract_reused_total 1"));
    // Other options: recomputed.
    let mut no_tables = options();
    no_tables["tables"] = json!(false);
    let (_, value) = call(&h, &extract_body(no_tables)).await;
    assert_eq!(value["manifest"]["reused"], false);
    assert_eq!(value["manifest"]["totals"]["tables"], 0);
    // New source bytes (a new upload): recomputed.
    h.store.insert(&source_key(), b"%PDF-replaced");
    let (_, value) = call(&h, &extract_body(options())).await;
    assert_eq!(value["manifest"]["reused"], false);
    assert_eq!(source.reads.load(Ordering::SeqCst), 9);
    // A corrupt stored result is ignored and replaced.
    h.store.insert(&result_key(ORG), b"{not json");
    let (_, value) = call(&h, &extract_body(options())).await;
    assert_eq!(value["manifest"]["reused"], false);
    assert!(ExtractDocument::from_bytes(&h.store.object(&result_key(ORG)).unwrap()).is_some());
}

#[tokio::test]
async fn invalid_options_are_422_with_the_option_name_only() {
    let h = extract_harness(Arc::new(FakePdf::default()), &[]);
    let cases = [
        ("tables", json!("yes"), "options.tables"),
        ("max_pages", json!(0), "options.max_pages"),
        (
            "min_chars_per_page",
            json!(10_000_000),
            "options.min_chars_per_page",
        ),
        ("result_key", json!(source_key()), "options.result_key"),
        (
            "result_key",
            json!(format!("{}/docproc/../../x.json", prefix(ORG))),
            "options.result_key",
        ),
        ("secret_text", json!("leak-me-not"), "options"),
    ];
    for (name, bad, field) in cases {
        let mut request = options();
        request[name] = bad;
        let (status, value) = call(&h, &extract_body(request)).await;
        assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{name}");
        assert_eq!(error_code(&value), "invalid_request");
        assert_eq!(value["error"]["field"], field, "{name}");
        assert_eq!(value["error"]["request_id"], "req-42");
        assert!(!value.to_string().contains("leak-me-not"));
    }
    // The upload is never overwritten.
    assert_eq!(h.store.object(&source_key()).unwrap(), b"%PDF-own".to_vec());
}

#[tokio::test]
async fn authorization_and_tenant_isolation() {
    let source = Arc::new(FakePdf::default());
    let h = extract_harness(source.clone(), &[]);
    let request = extract_body(options());
    let (status, value, _) = send(&h.state, post(Operation::Extract, None, &request)).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert_eq!(error_code(&value), "unauthorized");
    // A token for another operation.
    let wrong_op = token(&claims(Operation::Ocr));
    let (status, _, _) = send(
        &h.state,
        post(Operation::Extract, Some(&wrong_op), &request),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    // Org A's token, org B's document.
    let mut other = body(OTHER_ORG);
    let mut other_options = options();
    other_options["result_key"] = json!(result_key(OTHER_ORG));
    other["options"] = other_options;
    let (status, value) = call(&h, &other).await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(error_code(&value), "forbidden");
    // Org A's request writing its result into org B's folder.
    let mut cross = options();
    cross["result_key"] = json!(result_key(OTHER_ORG));
    let (status, value) = call(&h, &extract_body(cross)).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(value["error"]["field"], "options.result_key");
    assert!(h.store.object(&result_key(OTHER_ORG)).is_none());
    assert_eq!(source.reads.load(Ordering::SeqCst), 0);
}

#[tokio::test]
async fn encrypted_and_malformed_pdfs_are_typed_safe_errors() {
    let h = extract_harness(Arc::new(FakePdf::default()), &[]);
    h.store.insert(&source_key(), b"%PDF-enc secret body");
    let (status, value) = call(&h, &extract_body(options())).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(error_code(&value), "pdf_encrypted");
    assert_eq!(value["error"]["retryable"], false);
    assert_eq!(value["error"]["request_id"], "req-42");
    h.store.insert(&source_key(), b"GIF89a secret body");
    let (status, value) = call(&h, &extract_body(options())).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(error_code(&value), "pdf_malformed");
    assert!(!value.to_string().contains("secret body"));
    assert!(!value.to_string().contains("uploads/"));
    assert!(h.store.object(&result_key(ORG)).is_none());
}

#[tokio::test]
async fn storage_failures_are_safe_errors() {
    let h = extract_harness(Arc::new(FakePdf::default()), &[]);
    let mut missing = extract_body(options());
    missing["object_key"] = json!(format!("{}/missing.pdf", prefix(ORG)));
    let (status, value) = call(&h, &missing).await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert_eq!(error_code(&value), "object_not_found");
    h.store.set_unavailable(true);
    let (status, value) = call(&h, &extract_body(options())).await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(value["error"]["retryable"], true);
}

#[tokio::test]
async fn routed_documents_name_their_reasons() {
    let h = extract_harness(Arc::new(FakePdf::default()), &[]);
    h.store.insert(&source_key(), b"%PDF-rotated");
    let (status, value) = call(&h, &extract_body(options())).await;
    assert_eq!(status, StatusCode::OK);
    let manifest = &value["manifest"];
    assert_eq!(manifest["route"], json!(["rotated_page"]));
    assert_eq!(manifest["pages"].as_array().unwrap().len(), 3);
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("rudix_docproc_extract_routes_total{reason=\"rotated_page\"} 1"));
}

#[tokio::test]
async fn a_document_over_the_service_page_limit_is_routed_unread() {
    let source = Arc::new(FakePdf::default());
    let h = extract_harness(source.clone(), &[("DOCPROC_MAX_PAGES", "2")]);
    h.store.insert(&source_key(), b"%PDF-rotated");
    let (status, value) = call(&h, &extract_body(options())).await;
    assert_eq!(status, StatusCode::OK);
    let manifest = &value["manifest"];
    // The service limit (2) is below the backend's (500): the Python path extracts it, so
    // no page is read or analysed (the rotated page is never seen).
    assert_eq!(manifest["route"], json!(["page_limit"]));
    assert_eq!(manifest["max_pages"], 2);
    assert_eq!(manifest["pages"].as_array().unwrap().len(), 0);
    assert_eq!(source.reads.load(Ordering::SeqCst), 0);
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("rudix_docproc_extract_routes_total{reason=\"page_limit\"} 1"));
}

#[tokio::test]
async fn request_timeout_cancels_the_remaining_pages() {
    let source = Arc::new(FakePdf {
        delay_ms: 80,
        ..FakePdf::default()
    });
    let h = extract_harness(
        source.clone(),
        &[
            ("DOCPROC_REQUEST_TIMEOUT_MS", "100"),
            ("DOCPROC_PAGE_TIMEOUT_MS", "100"),
        ],
    );
    h.store.insert(&source_key(), b"%PDF-long");
    let (status, value) = call(&h, &extract_body(options())).await;
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT);
    assert_eq!(error_code(&value), "timeout");
    // Batches of two pages: the flag stops the job after the batch in flight.
    tokio::time::sleep(Duration::from_millis(500)).await;
    assert!(source.reads.load(Ordering::SeqCst) < 10);
    assert!(h.store.object(&result_key(ORG)).is_none());
}

#[tokio::test]
async fn extract_off_answers_not_implemented() {
    let off = harness(Arc::new(ServiceExecutor::new(None)), &[]);
    let (status, value) = call(&off, &extract_body(options())).await;
    assert_eq!(status, StatusCode::NOT_IMPLEMENTED);
    assert_eq!(error_code(&value), "not_implemented");
    assert!(!ServiceExecutor::new(None).extract_enabled());
    // Without PDFium extraction is off.
    let metrics = Metrics::new("test").unwrap();
    assert!(build_extract(None, 2, metrics.clone()).is_none());
    let on = ServiceExecutor::new(None).with_extract(docproc_api::extract_operation(
        Arc::new(FakePdf::default()),
        2,
        metrics,
    ));
    assert!(on.extract_enabled());
    // The extraction operation does not answer OCR.
    let h = extract_harness(Arc::new(FakePdf::default()), &[]);
    let auth = token(&claims(Operation::Ocr));
    let (status, _, _) = send(
        &h.state,
        post(Operation::Ocr, Some(&auth), &extract_body(json!({}))),
    )
    .await;
    assert_eq!(status, StatusCode::NOT_IMPLEMENTED);
}
