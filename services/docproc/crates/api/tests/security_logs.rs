//! Log safety of refused hostile requests (R15-07): a replayed token, a full nonce cache, a
//! text input over the memory budget, and a staged archive are logged by reason and IDs
//! only, never with the token, the nonce, the object key, or document text. Its own test
//! binary (see `logs.rs`).
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::sync::{Arc, Mutex};

use axum::http::StatusCode;
use common::text_fakes::*;
use common::*;
use docproc_core::Operation;
use serde_json::json;

#[derive(Clone, Default)]
struct Captured(Arc<Mutex<Vec<u8>>>);

impl std::io::Write for Captured {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().write(buf)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl<'a> tracing_subscriber::fmt::MakeWriter<'a> for Captured {
    type Writer = Captured;
    fn make_writer(&'a self) -> Self::Writer {
        self.clone()
    }
}

#[tokio::test(flavor = "current_thread")]
async fn refused_hostile_requests_log_reasons_but_no_text_tokens_or_keys() {
    let captured = Captured::default();
    let subscriber = tracing_subscriber::fmt()
        .json()
        .with_writer(captured.clone())
        .with_max_level(tracing::Level::DEBUG)
        .finish();
    let _guard = tracing::subscriber::set_default(subscriber);
    let h = text_harness_with(&[
        ("DOCPROC_MAX_JOB_MEMORY_BYTES", "4096"),
        ("DOCPROC_NONCE_CACHE_SIZE", "4"),
    ]);
    let op = Operation::Chunk;
    let secret_page = format!("{SECRET_TEXT} {}", "padding ".repeat(80));
    let input = json!({"version": 1, "pages": [{"page_number": 1, "text": secret_page}]});
    h.store
        .insert(&input_key(ORG, op), input.to_string().as_bytes());
    let auth = token(&claims(op));
    let (status, _, _) = send(&h.state, post(op, Some(&auth), &request(op, options(op)))).await;
    assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE);
    let (status, _, _) = send(&h.state, post(op, Some(&auth), &request(op, options(op)))).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    h.store.insert(
        &input_key(ORG, op),
        b"PK\x03\x04 confidential archive member",
    );
    let (status, _) = call(&h, op, &request(op, options(op))).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    for _ in 0..3 {
        call(&h, op, &request(op, options(op))).await;
    }
    let logs = String::from_utf8(captured.0.lock().unwrap().clone()).unwrap();
    for reason in ["token_replayed", "nonce_cache_full", "payload_too_large"] {
        assert!(logs.contains(reason), "missing {reason}");
    }
    for leaked in [
        auth.as_str(),
        "test-nonce-",
        SECRET_TEXT,
        "padding",
        "confidential archive member",
        "uploads/",
        "docproc/base",
        SECRET,
    ] {
        assert!(!logs.contains(leaked), "log leaked {leaked}");
    }
}
