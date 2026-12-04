//! `POST /v1/ocr` (R15-04) through the HTTP layer, with a fake rasterizer and recognizer
//! (PDFium is not installed on developer machines; `crates/ocr/tests/pdfium_parity.rs` runs
//! the real libraries where it is). Success, reuse, validation, authorization, tenant
//! isolation, safe errors, cancellation, and the OCR-off fallback.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use axum::http::StatusCode;
use common::ocr_fakes::*;
use common::*;
use docproc_api::executor::ServiceExecutor;
use docproc_api::{available_languages, bind_library, build_ocr, ocr_operation};
use docproc_core::ocr::OcrDocument;
use docproc_core::Operation;
use docproc_telemetry::Metrics;
use serde_json::{json, Value};

#[tokio::test]
async fn ocr_writes_the_result_and_returns_a_text_free_manifest() {
    let recognizer = Arc::new(CountingRecognizer::default());
    let h = ocr_harness(recognizer.clone(), &[]);
    let (status, value) = call(&h, &ocr_body(options())).await;
    assert_eq!(status, StatusCode::OK, "{value}");
    let manifest = &value["manifest"];
    assert_eq!(manifest["kind"], "ocr");
    assert_eq!(manifest["status"], "partial");
    assert_eq!(manifest["reused"], false);
    assert_eq!(manifest["languages"], json!(["eng", "deu"]));
    assert_eq!(manifest["result_key"], result_key(ORG));
    let pages: Vec<Value> = manifest["pages"].as_array().unwrap().clone();
    assert_eq!(
        pages
            .iter()
            .map(|p| p["page_number"].clone())
            .collect::<Vec<_>>(),
        vec![json!(2), json!(1), json!(9)]
    );
    assert_eq!(pages[2]["warning"], "page_out_of_range");
    assert_eq!(pages[0]["tesseract_confidence"], 0.87);
    assert!(!value.to_string().contains(PAGE_TEXT));
    assert_eq!(recognizer.calls.load(Ordering::SeqCst), 2);
    // The result object holds the text, under the document's docproc folder.
    let stored = h.store.object(&result_key(ORG)).unwrap();
    let document = OcrDocument::from_bytes(&stored).unwrap();
    assert_eq!(
        document.pages[0].text,
        format!("{PAGE_TEXT} page 2 (eng+deu)")
    );
    assert_eq!(manifest["result_bytes"], stored.len());
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("rudix_docproc_ocr_pages_total{outcome=\"completed\"} 2"));
    assert!(metrics.contains("rudix_docproc_ocr_pages_total{outcome=\"page_out_of_range\"} 1"));
    assert!(metrics.contains("rudix_docproc_ocr_page_duration_seconds_count 3"));
}

#[tokio::test]
async fn a_retry_reuses_the_stored_result_unless_source_or_options_changed() {
    let recognizer = Arc::new(CountingRecognizer::default());
    let h = ocr_harness(recognizer.clone(), &[]);
    let (_, first) = call(&h, &ocr_body(options())).await;
    let (status, again) = call(&h, &ocr_body(options())).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(again["manifest"]["reused"], true);
    assert_eq!(
        again["manifest"]["result_sha256"],
        first["manifest"]["result_sha256"]
    );
    assert_eq!(recognizer.calls.load(Ordering::SeqCst), 2);
    assert!(h
        .state
        .metrics
        .render()
        .unwrap()
        .contains("rudix_docproc_ocr_reused_total 1"));
    // Other options: recomputed.
    let mut fewer = options();
    fewer["pages"] = json!([1]);
    let (_, value) = call(&h, &ocr_body(fewer)).await;
    assert_eq!(value["manifest"]["reused"], false);
    assert_eq!(recognizer.calls.load(Ordering::SeqCst), 3);
    // New source bytes (a new upload): recomputed.
    h.store
        .insert(&format!("{}.pdf", prefix(ORG)), b"%PDF-replaced");
    let (_, value) = call(&h, &ocr_body(options())).await;
    assert_eq!(value["manifest"]["reused"], false);
    assert_eq!(recognizer.calls.load(Ordering::SeqCst), 5);
    // A corrupt stored result is ignored and replaced.
    h.store.insert(&result_key(ORG), b"{not json");
    let (_, value) = call(&h, &ocr_body(options())).await;
    assert_eq!(value["manifest"]["reused"], false);
    assert!(OcrDocument::from_bytes(&h.store.object(&result_key(ORG)).unwrap()).is_some());
}

#[tokio::test]
async fn a_result_with_a_transient_page_failure_is_recomputed() {
    let recognizer = Arc::new(CountingRecognizer {
        fail_calls: AtomicUsize::new(1),
        ..CountingRecognizer::default()
    });
    let h = ocr_harness(recognizer.clone(), &[]);
    let (_, first) = call(&h, &ocr_body(options())).await;
    let warnings: Vec<Value> = first["manifest"]["pages"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| p["warning"].clone())
        .collect();
    assert!(
        warnings.contains(&json!("recognize_failed")),
        "{warnings:?}"
    );
    // The retry runs OCR again instead of reusing the failed page.
    let (_, second) = call(&h, &ocr_body(options())).await;
    assert_eq!(second["manifest"]["reused"], false);
    assert_eq!(second["manifest"]["status"], "partial");
    assert!(!second.to_string().contains("recognize_failed"));
    assert_eq!(recognizer.calls.load(Ordering::SeqCst), 4);
    // A result whose only failure is permanent (page out of range) is reused.
    let (_, third) = call(&h, &ocr_body(options())).await;
    assert_eq!(third["manifest"]["reused"], true);
    assert_eq!(recognizer.calls.load(Ordering::SeqCst), 4);
}

#[tokio::test]
async fn invalid_options_are_422_with_the_option_name_only() {
    let h = ocr_harness(Arc::new(CountingRecognizer::default()), &[]);
    let cases = [
        ("languages", json!("ita"), "options.languages"),
        ("pages", json!("all"), "options.pages"),
        ("dpi", json!(5000), "options.dpi"),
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
        ("secret_text", json!("leak-me-not"), "options"),
    ];
    for (name, bad, field) in cases {
        let mut request = options();
        request[name] = bad;
        let (status, value) = call(&h, &ocr_body(request)).await;
        assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{name}");
        assert_eq!(error_code(&value), "invalid_request");
        assert_eq!(value["error"]["field"], field);
        assert_eq!(value["error"]["request_id"], "req-42");
        assert!(!value.to_string().contains("leak-me-not"));
        assert!(!value.to_string().contains("ita"));
    }
    // The upload is never overwritten.
    assert_eq!(
        h.store.object(&format!("{}.pdf", prefix(ORG))).unwrap(),
        b"%PDF-own".to_vec()
    );
}

#[tokio::test]
async fn authorization_and_tenant_isolation() {
    let recognizer = Arc::new(CountingRecognizer::default());
    let h = ocr_harness(recognizer.clone(), &[]);
    // No token.
    let (status, value, _) = send(&h.state, post(Operation::Ocr, None, &ocr_body(options()))).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert_eq!(error_code(&value), "unauthorized");
    // A token for another operation.
    let wrong_op = token(&claims(Operation::Extract));
    let (status, _, _) = send(
        &h.state,
        post(Operation::Ocr, Some(&wrong_op), &ocr_body(options())),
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
    let (status, value) = call(&h, &ocr_body(cross)).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(value["error"]["field"], "options.result_key");
    assert!(h.store.object(&result_key(OTHER_ORG)).is_none());
    assert_eq!(recognizer.calls.load(Ordering::SeqCst), 0);
}

#[tokio::test]
async fn storage_failures_are_safe_errors() {
    let h = ocr_harness(Arc::new(CountingRecognizer::default()), &[]);
    let mut missing = ocr_body(options());
    missing["object_key"] = json!(format!("{}/missing.pdf", prefix(ORG)));
    let (status, value) = call(&h, &missing).await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert_eq!(error_code(&value), "object_not_found");
    h.store.set_unavailable(true);
    let (status, value) = call(&h, &ocr_body(options())).await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(value["error"]["retryable"], true);
    assert!(!value.to_string().contains("uploads/"));
}

#[tokio::test]
async fn a_non_pdf_fails_every_page_without_an_error() {
    let h = ocr_harness(Arc::new(CountingRecognizer::default()), &[]);
    h.store.insert(&format!("{}.pdf", prefix(ORG)), b"GIF89a");
    let (status, value) = call(&h, &ocr_body(options())).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value["manifest"]["status"], "failed");
    assert_eq!(value["manifest"]["pages"][0]["warning"], "pdf_open_failed");
    let mut empty = options();
    empty["pages"] = json!([]);
    let (_, value) = call(&h, &ocr_body(empty)).await;
    assert_eq!(value["manifest"]["status"], "skipped");
}

#[tokio::test]
async fn request_timeout_cancels_the_remaining_pages() {
    let recognizer = Arc::new(CountingRecognizer {
        delay_ms: 80,
        ..CountingRecognizer::default()
    });
    let h = ocr_harness(
        recognizer.clone(),
        &[
            ("DOCPROC_REQUEST_TIMEOUT_MS", "100"),
            ("DOCPROC_PAGE_TIMEOUT_MS", "100"),
            ("DOCPROC_MAX_JOB_MEMORY_BYTES", "1"),
        ],
    );
    let mut many = options();
    many["pages"] = json!([1, 2, 3, 1, 2, 3, 1, 2, 3]);
    let (status, value) = call(&h, &ocr_body(many)).await;
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT);
    assert_eq!(error_code(&value), "timeout");
    // One page in flight at a time (memory budget); the flag stops the rest.
    tokio::time::sleep(Duration::from_millis(400)).await;
    assert!(recognizer.calls.load(Ordering::SeqCst) < 9);
    assert!(h.store.object(&result_key(ORG)).is_none());
}

#[tokio::test]
async fn an_abandoned_job_keeps_its_slot_until_its_page_finishes() {
    // One slot, no queue. The request gives up at 100 ms; the page in flight runs to 300 ms
    // and keeps the slot (its raster is still in memory), so a new job is refused until then.
    let recognizer = Arc::new(CountingRecognizer {
        delay_ms: 300,
        ..CountingRecognizer::default()
    });
    let h = ocr_harness(
        recognizer.clone(),
        &[
            ("DOCPROC_REQUEST_TIMEOUT_MS", "100"),
            ("DOCPROC_PAGE_TIMEOUT_MS", "100"),
            ("DOCPROC_MAX_CONCURRENT_JOBS", "1"),
            ("DOCPROC_MAX_QUEUED_JOBS", "0"),
        ],
    );
    let mut one = options();
    one["pages"] = json!([1]);
    let (status, _) = call(&h, &ocr_body(one.clone())).await;
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT);
    // Let the runtime tear the aborted task down; the page still runs.
    tokio::time::sleep(Duration::from_millis(50)).await;
    let (status, value) = call(&h, &ocr_body(one.clone())).await;
    assert_eq!(status, StatusCode::TOO_MANY_REQUESTS, "{value}");
    assert_eq!(error_code(&value), "busy");
    tokio::time::sleep(Duration::from_millis(500)).await;
    let (status, _) = call(&h, &ocr_body(one)).await;
    // The slot is free again: the job runs (and times out on its own page).
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT);
    assert_eq!(recognizer.calls.load(Ordering::SeqCst), 2);
}

#[tokio::test]
async fn ocr_off_and_other_operations_answer_not_implemented() {
    let off = harness(Arc::new(ServiceExecutor::new(None)), &[]);
    let (status, value) = call(&off, &ocr_body(options())).await;
    assert_eq!(status, StatusCode::NOT_IMPLEMENTED);
    assert_eq!(error_code(&value), "not_implemented");
    assert!(!ServiceExecutor::new(None).ocr_enabled());
    let on = ocr_harness(Arc::new(CountingRecognizer::default()), &[]);
    for op in [
        Operation::Extract,
        Operation::Chunk,
        Operation::NormalizeScan,
    ] {
        let auth = token(&claims(op));
        let (status, _, _) = send(&on.state, post(op, Some(&auth), &ocr_body(options()))).await;
        assert_eq!(status, StatusCode::NOT_IMPLEMENTED, "{op}");
    }
}

#[test]
fn the_operation_starts_only_with_an_installed_language() {
    let configured: Vec<String> = vec!["eng".into(), "deu".into(), "fas".into()];
    assert_eq!(
        available_languages(&configured, |code| code != "deu"),
        vec!["eng", "fas"]
    );
    let metrics = Metrics::new("test").unwrap();
    let recognizer = Arc::new(CountingRecognizer::default());
    let none = ocr_operation(
        &ocr_config(1),
        Arc::new(FakePdf),
        recognizer.clone(),
        |_| false,
        metrics.clone(),
    );
    assert!(none.is_none());
    let some = ocr_operation(
        &ocr_config(1),
        Arc::new(FakePdf),
        recognizer,
        |code| code == "eng",
        metrics.clone(),
    );
    assert!(ServiceExecutor::new(some).ocr_enabled());
    // Without PDFium (not configured, or not loadable) OCR is off.
    assert!(bind_library(&ocr_config(1)).is_none());
    let mut missing = ocr_config(1);
    missing.pdfium_library = Some("/nonexistent/libpdfium.so".into());
    assert!(bind_library(&missing).is_none());
    assert!(build_ocr(&missing, None, metrics).is_none());
}
