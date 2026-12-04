//! Log safety: request logs carry IDs and outcomes, never tokens, secrets, object keys,
//! options, or document bytes. Its own test binary, so no other test's callsite interest
//! caching hides events from the scoped subscriber.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::io::Write as _;
use std::sync::{Arc, Mutex};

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
async fn logs_carry_ids_but_never_tokens_secrets_keys_or_options() {
    let captured = Captured::default();
    let subscriber = tracing_subscriber::fmt()
        .json()
        .with_writer(captured.clone())
        .with_max_level(tracing::Level::DEBUG)
        .finish();
    let _guard = tracing::subscriber::set_default(subscriber);
    let h = harness(Arc::new(ReadingExecutor), &[]);
    let auth = token(&claims(Operation::Ocr));
    let fresh = token(&claims(Operation::Ocr));
    let mut request = body(OTHER_ORG);
    request["options"] = json!({"note": "confidential-option-text"});
    send(&h.state, post(Operation::Ocr, Some(&auth), &request)).await;
    send(&h.state, post(Operation::Ocr, Some(&fresh), &body(ORG))).await;
    // A replayed token is refused and logged by reason only.
    send(&h.state, post(Operation::Ocr, Some(&auth), &body(ORG))).await;
    send(
        &h.state,
        post(Operation::Ocr, Some("v1.bad.token"), &body(ORG)),
    )
    .await;
    let mut out = Vec::new();
    out.write_all(&captured.0.lock().unwrap()).unwrap();
    let logs = String::from_utf8(out).unwrap();
    assert!(logs.contains("token scope refused"));
    assert!(logs.contains(OTHER_ORG));
    assert!(logs.contains("request finished"));
    assert!(logs.contains("token_replayed"));
    for secret in [
        auth.as_str(),
        fresh.as_str(),
        "test-nonce-",
        SECRET,
        "docproc-secret-key",
        "confidential-option-text",
        "uploads/",
        "%PDF",
        "v1.bad.token",
    ] {
        assert!(!logs.contains(secret), "log leaked {secret}");
    }
}
