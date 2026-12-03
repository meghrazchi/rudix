//! Security review tests (R15-07): token replay and expiry, tenant isolation of object keys,
//! oversized objects, hostile archives, timeouts. Log safety has its own binaries
//! (`logs.rs`, `*_logs.rs`, `security_logs.rs`).
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::sync::Arc;

use axum::http::{header, StatusCode};
use common::*;
use docproc_core::Operation;
use serde_json::json;

#[tokio::test]
async fn a_replayed_token_is_refused_on_every_operation() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    for op in Operation::ALL {
        let auth = token(&claims(op));
        let (first, _, _) = send(&h.state, post(op, Some(&auth), &body(ORG))).await;
        assert_eq!(first, StatusCode::OK, "{op}");
        let (status, value, _) = send(&h.state, post(op, Some(&auth), &body(ORG))).await;
        assert_eq!(status, StatusCode::UNAUTHORIZED, "{op}");
        assert_eq!(
            value,
            json!({"error": {"code": "unauthorized", "message": "Authentication failed", "retryable": false}})
        );
    }
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("rudix_docproc_rejections_total{reason=\"token_replayed\"} 4"));
}

#[tokio::test]
async fn a_nonce_is_spent_even_when_its_first_request_fails() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    let auth = token(&claims(Operation::Ocr));
    // First use: refused for scope (another tenant's body). The nonce is spent anyway, so the
    // token cannot be retried with a corrected body.
    let (first, _, _) = send(
        &h.state,
        post(Operation::Ocr, Some(&auth), &body(OTHER_ORG)),
    )
    .await;
    assert_eq!(first, StatusCode::FORBIDDEN);
    let (status, _, _) = send(&h.state, post(Operation::Ocr, Some(&auth), &body(ORG))).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    // A token that fails verification spends nothing: its nonce is not admitted.
    let mut expired = claims(Operation::Ocr);
    expired.iat = NOW - 200;
    expired.exp = NOW;
    let (status, _, _) = send(
        &h.state,
        post(Operation::Ocr, Some(&token(&expired)), &body(ORG)),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert_eq!(h.state.nonces.len(), 1);
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("reason=\"token_expired\""));
}

#[tokio::test]
async fn the_same_nonce_under_another_signature_is_still_a_replay() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    let mut ocr = claims(Operation::Ocr);
    let mut extract = claims(Operation::Extract);
    extract.nonce = ocr.nonce.clone();
    let (status, _, _) = send(
        &h.state,
        post(Operation::Ocr, Some(&token(&ocr)), &body(ORG)),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let (status, _, _) = send(
        &h.state,
        post(Operation::Extract, Some(&token(&extract)), &body(ORG)),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    // A fresh nonce with otherwise equal claims is a new token.
    ocr.nonce = nonce();
    let (status, _, _) = send(
        &h.state,
        post(Operation::Ocr, Some(&token(&ocr)), &body(ORG)),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
}

#[tokio::test]
async fn a_full_nonce_cache_answers_busy_and_recovers_when_tokens_expire() {
    let mut h = harness(
        Arc::new(ReadingExecutor),
        &[
            ("DOCPROC_NONCE_CACHE_SIZE", "1"),
            ("DOCPROC_RETRY_AFTER_SECONDS", "3"),
        ],
    );
    let (status, _, _) = send(
        &h.state,
        post(
            Operation::Ocr,
            Some(&token(&claims(Operation::Ocr))),
            &body(ORG),
        ),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let (status, value, headers) = send(
        &h.state,
        post(
            Operation::Ocr,
            Some(&token(&claims(Operation::Ocr))),
            &body(ORG),
        ),
    )
    .await;
    assert_eq!(status, StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(error_code(&value), "busy");
    assert_eq!(value["error"]["retryable"], true);
    assert_eq!(headers.get(header::RETRY_AFTER).unwrap(), "3");
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics.contains("reason=\"nonce_cache_full\""));
    // Once the first token has expired its nonce is dropped; a token valid at that time
    // is admitted.
    h.state.clock = Arc::new(|| NOW + 110);
    let mut later = claims(Operation::Ocr);
    later.iat = NOW + 100;
    later.exp = NOW + 200;
    let (status, _, _) = send(
        &h.state,
        post(Operation::Ocr, Some(&token(&later)), &body(ORG)),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
}

/// A ZIP whose one entry declares a 4 GiB expansion (local header and central directory):
/// what a DOCX zip bomb looks like to anything that does not inflate it.
fn zip_bomb() -> Vec<u8> {
    let mut bytes = b"PK\x03\x04\x14\x00\x00\x00\x08\x00".to_vec();
    bytes.extend_from_slice(&[0; 8]);
    bytes.extend_from_slice(&1024u32.to_le_bytes());
    bytes.extend_from_slice(&u32::MAX.to_le_bytes());
    bytes.extend_from_slice(b"\x11\x00\x00\x00word/document.xml");
    bytes.extend(std::iter::repeat_n(0u8, 1024));
    bytes.extend_from_slice(b"PK\x01\x02PK\x05\x06");
    bytes
}

#[tokio::test]
async fn a_zip_bomb_is_refused_by_every_operation_without_inflating_it() {
    use common::extract_fakes::{call as extract_call, extract_body, extract_harness, FakePdf};
    use common::ocr_fakes::{ocr_body, ocr_harness, CountingRecognizer};
    use common::text_fakes::{call as text_call, input_key, options, request, text_harness};

    // Extraction: the header check refuses it as malformed; PDFium never sees it.
    let source = Arc::new(FakePdf::default());
    let h = extract_harness(source, &[]);
    h.store.insert(&format!("{}.pdf", prefix(ORG)), &zip_bomb());
    let (status, value) = extract_call(&h, &extract_body(common::extract_fakes::options())).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(error_code(&value), "pdf_malformed");

    // OCR: every page fails `pdf_open_failed`; nothing is recognized.
    let recognizer = Arc::new(CountingRecognizer::default());
    let h = ocr_harness(recognizer.clone(), &[]);
    h.store.insert(&format!("{}.pdf", prefix(ORG)), &zip_bomb());
    let auth = token(&claims(Operation::Ocr));
    let (status, value, _) = send(
        &h.state,
        post(
            Operation::Ocr,
            Some(&auth),
            &ocr_body(common::ocr_fakes::options()),
        ),
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{value}");
    assert_eq!(
        value["manifest"]["fingerprint"]["counts"]["pages_completed"],
        0
    );
    for page in value["manifest"]["pages"].as_array().unwrap() {
        assert_eq!(page["warning"], "pdf_open_failed");
    }
    assert_eq!(
        recognizer.calls.load(std::sync::atomic::Ordering::SeqCst),
        0
    );

    // Text: a staged input is JSON only; an archive is an invalid input, never decompressed.
    let h = text_harness();
    for op in [Operation::Chunk, Operation::NormalizeScan] {
        h.store.insert(&input_key(ORG, op), &zip_bomb());
        let (status, value) = text_call(&h, op, &request(op, options(op))).await;
        assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY, "{op}");
        assert_eq!(value["error"]["field"], "object_key");
    }
}

#[tokio::test]
async fn oversized_objects_are_413_on_every_operation() {
    use common::extract_fakes::{call as extract_call, extract_body, extract_harness, FakePdf};
    use common::ocr_fakes::{ocr_body, ocr_harness, CountingRecognizer};
    use common::text_fakes::{call as text_call, input_key, options, request, text_harness_with};

    let limit = [("DOCPROC_MAX_FILE_BYTES", "1024")];
    let mut big_pdf = b"%PDF-1.7\n".to_vec();
    big_pdf.resize(1025, b' ');

    let h = extract_harness(Arc::new(FakePdf::default()), &limit);
    h.store.insert(&format!("{}.pdf", prefix(ORG)), &big_pdf);
    let (status, value) = extract_call(&h, &extract_body(common::extract_fakes::options())).await;
    assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE);
    assert_eq!(error_code(&value), "payload_too_large");

    let h = ocr_harness(Arc::new(CountingRecognizer::default()), &limit);
    h.store.insert(&format!("{}.pdf", prefix(ORG)), &big_pdf);
    let auth = token(&claims(Operation::Ocr));
    let (status, value, _) = send(
        &h.state,
        post(
            Operation::Ocr,
            Some(&auth),
            &ocr_body(common::ocr_fakes::options()),
        ),
    )
    .await;
    assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE);
    assert_eq!(error_code(&value), "payload_too_large");

    let h = text_harness_with(&limit);
    let big_input = json!({"version": 1, "pages": [{"page_number": 1, "text": "x".repeat(1100)}]});
    for op in [Operation::Chunk, Operation::NormalizeScan] {
        h.store
            .insert(&input_key(ORG, op), big_input.to_string().as_bytes());
        let (status, value) = text_call(&h, op, &request(op, options(op))).await;
        assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE, "{op}");
        assert_eq!(error_code(&value), "payload_too_large");
    }
}

#[tokio::test]
async fn text_inputs_over_the_job_memory_budget_are_413_and_max_size_inputs_run() {
    use common::text_fakes::{call as text_call, input_key, options, request, text_harness_with};

    // 8 bytes of budget per input byte (TEXT_MEMORY_FACTOR): 4 KiB admits a 512-byte input.
    let h = text_harness_with(&[("DOCPROC_MAX_JOB_MEMORY_BYTES", "4096")]);
    let pages = |len: usize| {
        let skeleton = json!({"version": 1, "pages": [{"page_number": 1, "text": ""}]});
        let pad = len - skeleton.to_string().len();
        json!({"version": 1, "pages": [{"page_number": 1, "text": "word ".repeat(pad / 5)
            + &"x".repeat(pad % 5)}]})
        .to_string()
    };
    for op in [Operation::Chunk, Operation::NormalizeScan] {
        let fits = pages(512);
        assert_eq!(fits.len(), 512);
        h.store.insert(&input_key(ORG, op), fits.as_bytes());
        let (status, value) = text_call(&h, op, &request(op, options(op))).await;
        assert_eq!(status, StatusCode::OK, "{op}: {value}");
        h.store.insert(&input_key(ORG, op), pages(513).as_bytes());
        let (status, value) = text_call(&h, op, &request(op, options(op))).await;
        assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE, "{op}");
        assert_eq!(error_code(&value), "payload_too_large");
        assert_eq!(value["error"]["retryable"], false);
    }
}

#[tokio::test]
async fn another_tenants_object_key_is_403_on_every_operation() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    for op in Operation::ALL {
        // A token for this organization with a body naming another tenant's object.
        let mut foreign_key = body(ORG);
        foreign_key["object_key"] = json!(format!("{}.pdf", prefix(OTHER_ORG)));
        let (status, value, _) =
            send(&h.state, post(op, Some(&token(&claims(op))), &foreign_key)).await;
        assert_eq!(status, StatusCode::FORBIDDEN, "{op}");
        assert_eq!(error_code(&value), "forbidden");
        assert!(!value.to_string().contains(OTHER_ORG));
        // A token signed for the other tenant's prefix but this organization is refused too.
        let mut foreign_prefix = claims(op);
        foreign_prefix.prefix = prefix(OTHER_ORG);
        let (status, _, _) = send(
            &h.state,
            post(op, Some(&token(&foreign_prefix)), &body(OTHER_ORG)),
        )
        .await;
        assert_eq!(status, StatusCode::FORBIDDEN, "{op}");
    }
}

#[tokio::test]
async fn a_text_request_past_its_deadline_is_a_safe_504() {
    // The 1 ms deadline covers body read, queue wait, and run, so it may fire before the
    // chunking starts: this checks the text path answers a safe, retryable 504. Cutting off
    // a job already running is `api.rs` `slow_jobs_time_out_and_free_their_slot`.
    use common::text_fakes::{call as text_call, options, request, text_harness_with};

    let h = text_harness_with(&[
        ("DOCPROC_REQUEST_TIMEOUT_MS", "1"),
        ("DOCPROC_PAGE_TIMEOUT_MS", "1"),
    ]);
    let mut big = String::new();
    for n in 0..4000 {
        big.push_str(&format!("Sentence number {n} of a long staged document. "));
    }
    let input = json!({"version": 1, "pages": [{"page_number": 1, "text": big}]});
    let op = Operation::Chunk;
    h.store.insert(
        &common::text_fakes::input_key(ORG, op),
        input.to_string().as_bytes(),
    );
    let (status, value) = text_call(&h, op, &request(op, options(op))).await;
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT, "{value}");
    assert_eq!(error_code(&value), "timeout");
    assert_eq!(value["error"]["retryable"], true);
}
