//! PDFium isolation (`DOCPROC_ISOLATE_PDFIUM`) through the HTTP layer and with the real
//! `worker` subcommand.
//!
//! Fake workers are `/bin/sh -c` scripts injected through `WorkerRunner::new`. The real
//! binary runs without PDFium everywhere (it must fail closed with the retryable
//! `internal`); with
//! `DOCPROC_PDFIUM_LIBRARY` set it also extracts and OCRs a document end to end, else that
//! part prints a skip note and passes, as the other PDFium tests do.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::ffi::OsString;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;

use axum::http::StatusCode;
use common::*;
use docproc_api::executor::ServiceExecutor;
use docproc_api::worker::protocol::{encode_frame, to_payload, WorkerResponse, MAX_RESPONSE_BYTES};
use docproc_api::worker::{extract_in_worker, ocr_in_worker, WorkerRunner};
use docproc_api::{extract_operation_with, ocr_operation_with};
use docproc_core::extract::{Page, PageOptions};
use docproc_core::ErrorCode;
use docproc_ocr::OcrJob;
use docproc_pdf::{ExtractEngine, ExtractJob};
use docproc_telemetry::Metrics;

const CAP: u64 = MAX_RESPONSE_BYTES;

fn temp_file(name: &str, bytes: &[u8]) -> PathBuf {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let n = NEXT.fetch_add(1, Ordering::SeqCst);
    let path = std::env::temp_dir().join(format!(
        "docproc-worker-test-{}-{n}-{name}",
        std::process::id()
    ));
    std::fs::write(&path, bytes).unwrap();
    path
}

fn shell(script: &str, extra: &[OsString], metrics: &Metrics) -> Arc<WorkerRunner> {
    let mut args = vec![OsString::from("-c"), OsString::from(script), "sh".into()];
    args.extend_from_slice(extra);
    Arc::new(WorkerRunner::new(
        "/bin/sh",
        args,
        Vec::new(),
        metrics.clone(),
    ))
}

fn isolated_extract(
    worker: Arc<WorkerRunner>,
    metrics: Metrics,
    overrides: &[(&'static str, &str)],
) -> (Harness, Arc<extract_fakes::FakePdf>) {
    let source = Arc::new(extract_fakes::FakePdf::default());
    let engine = ExtractEngine::new(source.clone(), 1);
    let operation = extract_operation_with(engine, metrics.clone(), Some(worker));
    let mut h = harness(
        Arc::new(ServiceExecutor::new(None).with_extract(operation)),
        overrides,
    );
    h.state.metrics = metrics;
    (h, source)
}

fn rendered(h: &Harness) -> String {
    h.state.metrics.render().unwrap()
}

fn ocr_harness(
    worker: Option<Arc<WorkerRunner>>,
    metrics: Metrics,
    overrides: &[(&'static str, &str)],
) -> Harness {
    let operation = ocr_operation_with(
        &ocr_fakes::ocr_config(1),
        Arc::new(ocr_fakes::FakePdf),
        Arc::new(ocr_fakes::CountingRecognizer::default()),
        |_| true,
        metrics.clone(),
        worker,
    );
    let mut h = harness(Arc::new(ServiceExecutor::new(operation)), overrides);
    h.state.metrics = metrics;
    h
}

fn in_process_extract(metrics: Metrics) -> Harness {
    let engine = ExtractEngine::new(Arc::new(extract_fakes::FakePdf::default()), 1);
    let operation = extract_operation_with(engine, metrics.clone(), None);
    let mut h = harness(
        Arc::new(ServiceExecutor::new(None).with_extract(operation)),
        &[],
    );
    h.state.metrics = metrics;
    h
}

/// The answer without the timing fields, which differ between any two runs.
fn comparable(mut value: serde_json::Value) -> serde_json::Value {
    if let Some(manifest) = value.get_mut("manifest").and_then(|m| m.as_object_mut()) {
        for key in ["duration_ms", "result_sha256", "result_bytes"] {
            manifest.remove(key);
        }
        if let Some(pages) = manifest.get_mut("pages").and_then(|p| p.as_array_mut()) {
            for page in pages {
                if let Some(page) = page.as_object_mut() {
                    page.remove("duration_ms");
                }
            }
        }
    }
    value
}

#[tokio::test]
async fn an_isolated_extraction_stores_the_worker_answer() {
    let metrics = Metrics::new("test").unwrap();
    let page = Page {
        page_number: 1,
        width: 612.0,
        height: 792.0,
        ..Page::default()
    };
    let answer = WorkerResponse::Extract {
        page_count: 1,
        pages: vec![page],
    };
    let file = temp_file("answer", &encode_frame(&to_payload(&answer).unwrap()));
    let worker = shell(
        "cat > /dev/null; cat \"$1\"",
        &[file.clone().into()],
        &metrics,
    );
    let (h, source) = isolated_extract(worker, metrics, &[]);
    let (status, value) =
        extract_fakes::call(&h, &extract_fakes::extract_body(extract_fakes::options())).await;
    let _ = std::fs::remove_file(file);
    assert_eq!(status, StatusCode::OK, "{value}");
    assert_eq!(value["manifest"]["page_count"], 1);
    assert_eq!(
        source.reads.load(Ordering::SeqCst),
        0,
        "nothing read in process"
    );
    assert!(h.store.object(&extract_fakes::result_key(ORG)).is_some());
    assert!(rendered(&h).contains("rudix_docproc_worker_exits_total{outcome=\"ok\"} 1"));
}

#[tokio::test]
async fn a_crashed_worker_is_pdf_malformed_and_nothing_is_stored() {
    let metrics = Metrics::new("test").unwrap();
    let worker = shell("cat > /dev/null; kill -SEGV $$", &[], &metrics);
    let (h, _) = isolated_extract(worker, metrics.clone(), &[]);
    let (status, value) =
        extract_fakes::call(&h, &extract_fakes::extract_body(extract_fakes::options())).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{value}");
    assert_eq!(error_code(&value), "pdf_malformed");
    assert_eq!(value["error"]["request_id"], "req-42");
    assert!(h.store.object(&extract_fakes::result_key(ORG)).is_none());
    assert!(rendered(&h).contains("rudix_docproc_worker_exits_total{outcome=\"crashed\"} 1"));

    // OCR maps a crash the same way: no result is stored, the backend falls back.
    let operation = ocr_operation_with(
        &ocr_fakes::ocr_config(1),
        Arc::new(ocr_fakes::FakePdf),
        Arc::new(ocr_fakes::CountingRecognizer::default()),
        |_| true,
        metrics.clone(),
        Some(shell("cat > /dev/null; printf garbage", &[], &metrics)),
    );
    let mut h = harness(Arc::new(ServiceExecutor::new(operation)), &[]);
    h.state.metrics = metrics;
    let (status, value) = ocr_fakes::call(&h, &ocr_fakes::ocr_body(ocr_fakes::options())).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{value}");
    assert_eq!(error_code(&value), "pdf_malformed");
    assert!(h.store.object(&ocr_fakes::result_key(ORG)).is_none());
    assert!(rendered(&h).contains("rudix_docproc_worker_exits_total{outcome=\"crashed\"} 2"));
}

#[tokio::test]
async fn a_worker_that_cannot_start_is_internal() {
    let metrics = Metrics::new("test").unwrap();
    let worker = Arc::new(WorkerRunner::new(
        "/nonexistent/rudix-docproc",
        vec!["worker".into()],
        Vec::new(),
        metrics.clone(),
    ));
    let (h, _) = isolated_extract(worker, metrics, &[]);
    let (status, value) =
        extract_fakes::call(&h, &extract_fakes::extract_body(extract_fakes::options())).await;
    assert_eq!(status, StatusCode::INTERNAL_SERVER_ERROR, "{value}");
    assert_eq!(error_code(&value), "internal");
    assert!(!value.to_string().contains("nonexistent"));
}

#[tokio::test]
async fn the_request_deadline_kills_the_worker_and_frees_the_slot() {
    let metrics = Metrics::new("test").unwrap();
    let worker = shell("exec sleep 30", &[], &metrics);
    let (h, _) = isolated_extract(
        worker,
        metrics,
        &[
            ("DOCPROC_REQUEST_TIMEOUT_MS", "300"),
            ("DOCPROC_PAGE_TIMEOUT_MS", "300"),
            ("DOCPROC_MAX_CONCURRENT_JOBS", "1"),
        ],
    );
    let (status, value) =
        extract_fakes::call(&h, &extract_fakes::extract_body(extract_fakes::options())).await;
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT, "{value}");
    assert_eq!(error_code(&value), "timeout");
    // The aborted job drops its worker handle, which kills the worker; the slot (the
    // limiter allows one job) is free again only once the worker has exited.
    let next = tokio::time::timeout(Duration::from_secs(10), h.state.limiter.acquire()).await;
    assert!(
        matches!(next, Ok(Ok(_))),
        "the slot is freed after the worker exited"
    );
    let text = rendered(&h);
    assert!(
        text.contains("rudix_docproc_worker_exits_total{outcome=\"killed\"} 1"),
        "{text}"
    );
}

fn real_worker(env: Vec<(String, String)>, metrics: &Metrics) -> WorkerRunner {
    WorkerRunner::new(
        env!("CARGO_BIN_EXE_rudix-docproc"),
        vec!["worker".into()],
        env,
        metrics.clone(),
    )
}

fn extract_job() -> ExtractJob {
    ExtractJob {
        max_pages: 4,
        requested_max_pages: 4,
        page: PageOptions {
            min_chars_per_page: 5,
            tables: true,
            images: true,
            whitespace_tables: false,
        },
    }
}

/// One page with a line of Helvetica text and a correct cross-reference table.
fn text_pdf() -> Vec<u8> {
    let content = b"BT /F1 12 Tf 72 720 Td (Isolated worker report) Tj ET";
    let objects: Vec<Vec<u8>> = vec![
        b"<< /Type /Catalog /Pages 2 0 R >>".to_vec(),
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>".to_vec(),
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] \
          /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
            .to_vec(),
        [
            format!("<< /Length {} >>\nstream\n", content.len()).as_bytes(),
            content.as_slice(),
            b"\nendstream",
        ]
        .concat(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".to_vec(),
    ];
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut offsets = Vec::new();
    for (index, body) in objects.iter().enumerate() {
        offsets.push(out.len());
        out.extend_from_slice(format!("{} 0 obj\n", index + 1).as_bytes());
        out.extend_from_slice(body);
        out.extend_from_slice(b"\nendobj\n");
    }
    let xref = out.len();
    out.extend_from_slice(b"xref\n0 6\n0000000000 65535 f \n");
    for offset in offsets {
        out.extend_from_slice(format!("{offset:010} 00000 n \n").as_bytes());
    }
    out.extend_from_slice(
        format!("trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n").as_bytes(),
    );
    out
}

#[tokio::test]
async fn the_real_worker_without_pdfium_fails_closed() {
    let metrics = Metrics::new("test").unwrap();
    let worker = real_worker(Vec::new(), &metrics);
    let result = extract_in_worker(&worker, &extract_job(), &text_pdf(), CAP, ()).await;
    // PDFium does not bind in the worker: a deployment fault, retryable, never a verdict
    // on the document.
    assert_eq!(result.err(), Some(ErrorCode::Internal));
    let setup = metrics
        .worker_exits
        .with_label_values(&["setup_failed"])
        .get();
    assert_eq!(setup, 1);
    assert_eq!(
        metrics.worker_exits.with_label_values(&["crashed"]).get(),
        0
    );
}

#[tokio::test]
async fn the_real_worker_extracts_and_ocrs_with_pdfium() {
    let Ok(library) = std::env::var("DOCPROC_PDFIUM_LIBRARY") else {
        eprintln!("skipped: DOCPROC_PDFIUM_LIBRARY is not set");
        return;
    };
    let metrics = Metrics::new("test").unwrap();
    let mut env = vec![
        ("DOCPROC_PDFIUM_LIBRARY".to_string(), library),
        ("DOCPROC_EXTRACT_THREADS".to_string(), "1".to_string()),
        ("DOCPROC_OCR_THREADS".to_string(), "1".to_string()),
        ("DOCPROC_LOG_FORMAT".to_string(), "text".to_string()),
    ];
    for name in ["TESSDATA_PREFIX", "DOCPROC_TESSDATA_PREFIX"] {
        if let Ok(value) = std::env::var(name) {
            env.push((name.to_string(), value));
        }
    }
    let worker = real_worker(env, &metrics);
    let run = extract_in_worker(&worker, &extract_job(), &text_pdf(), CAP, ())
        .await
        .expect("extracts");
    assert_eq!(run.page_count, 1);
    assert!(run.pages[0]
        .section_text()
        .contains("Isolated worker report"));
    // Not a PDF, and a PDF PDFium cannot open: typed open errors, not crashes.
    for bytes in [b"GIF89a not a pdf".as_slice(), b"%PDF-1.7\nbroken"] {
        let result = extract_in_worker(&worker, &extract_job(), bytes, CAP, ()).await;
        assert_eq!(result.err(), Some(ErrorCode::PdfMalformed));
    }
    let job = OcrJob {
        pages: vec![1, 2],
        languages: "eng".into(),
        dpi: 150,
        page_timeout: Duration::from_secs(60),
        max_page_pixels: 40_000_000,
        max_in_flight: 1,
    };
    let pages = ocr_in_worker(&worker, &job, &text_pdf(), CAP, ())
        .await
        .expect("ocr answers");
    assert_eq!(pages.len(), 2);
    assert_eq!(pages[0].page_number, 1);
    assert_eq!(
        pages[1].warning.map(|w| w.as_str()),
        Some("page_out_of_range")
    );
    assert_eq!(metrics.worker_exits.with_label_values(&["ok"]).get(), 4);
    assert_eq!(
        metrics.worker_exits.with_label_values(&["crashed"]).get(),
        0
    );
}

#[tokio::test]
async fn inputs_without_a_pdf_header_answer_as_with_isolation_off() {
    for bytes in [b"".as_slice(), b"GIF89a not a pdf", b"PK\x03\x04 zip"] {
        // Extraction: a worker that would crash proves none is started.
        let metrics = Metrics::new("test").unwrap();
        let crash = shell("kill -9 $$", &[], &metrics);
        let (isolated, _) = isolated_extract(crash, metrics.clone(), &[]);
        let plain = in_process_extract(Metrics::new("test").unwrap());
        let mut answers = Vec::new();
        for h in [&isolated, &plain] {
            h.store.insert(&extract_fakes::source_key(), bytes);
            let body = extract_fakes::extract_body(extract_fakes::options());
            let (status, value) = extract_fakes::call(h, &body).await;
            answers.push((status, comparable(value)));
        }
        assert_eq!(answers[0], answers[1], "extract {bytes:?}");
        assert_eq!(error_code(&answers[0].1), "pdf_malformed");
        assert!(!rendered(&isolated).contains("worker_exits_total{"));

        // OCR: 200 with every page `pdf_open_failed`, stored as with isolation off.
        let metrics = Metrics::new("test").unwrap();
        let crash = shell("kill -9 $$", &[], &metrics);
        let isolated = ocr_harness(Some(crash), metrics, &[]);
        let plain = ocr_harness(None, Metrics::new("test").unwrap(), &[]);
        let mut answers = Vec::new();
        for h in [&isolated, &plain] {
            h.store.insert(&extract_fakes::source_key(), bytes);
            let body = ocr_fakes::ocr_body(ocr_fakes::options());
            let (status, value) = ocr_fakes::call(h, &body).await;
            let stored = h.store.object(&ocr_fakes::result_key(ORG)).is_some();
            answers.push((status, comparable(value), stored));
        }
        assert_eq!(answers[0], answers[1], "ocr {bytes:?}");
        assert_eq!(answers[0].0, StatusCode::OK);
        assert!(answers[0].2, "stored");
        assert_eq!(
            answers[0].1["manifest"]["pages"][0]["warning"],
            "pdf_open_failed"
        );
        assert!(!rendered(&isolated).contains("worker_exits_total{"));
    }
}

#[tokio::test]
async fn an_ocr_request_deadline_kills_the_worker_and_frees_the_slot() {
    let metrics = Metrics::new("test").unwrap();
    let worker = shell("exec sleep 30", &[], &metrics);
    let h = ocr_harness(
        Some(worker),
        metrics,
        &[
            ("DOCPROC_REQUEST_TIMEOUT_MS", "300"),
            ("DOCPROC_PAGE_TIMEOUT_MS", "300"),
            ("DOCPROC_MAX_CONCURRENT_JOBS", "1"),
        ],
    );
    let (status, value) = ocr_fakes::call(&h, &ocr_fakes::ocr_body(ocr_fakes::options())).await;
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT, "{value}");
    let next = tokio::time::timeout(Duration::from_secs(10), h.state.limiter.acquire()).await;
    assert!(
        matches!(next, Ok(Ok(_))),
        "the slot is freed after the worker exited"
    );
    assert!(rendered(&h).contains("rudix_docproc_worker_exits_total{outcome=\"killed\"} 1"));
    assert!(h.store.object(&ocr_fakes::result_key(ORG)).is_none());
}
