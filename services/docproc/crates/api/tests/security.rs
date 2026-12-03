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
