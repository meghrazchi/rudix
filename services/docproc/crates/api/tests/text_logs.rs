//! Text operation log safety (R15-06): the `chunk finished` and `normalize-scan finished`
//! events carry IDs, counts, and durations, never page or chunk text, DLP matches, the
//! result key, or the object key. Its own test binary (see `logs.rs`).
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::sync::{Arc, Mutex};

use axum::http::StatusCode;
use common::text_fakes::*;
use common::*;
use docproc_core::Operation;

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
async fn text_logs_never_carry_text_or_keys() {
    let captured = Captured::default();
    let subscriber = tracing_subscriber::fmt()
        .json()
        .with_writer(captured.clone())
        .with_max_level(tracing::Level::DEBUG)
        .finish();
    let _guard = tracing::subscriber::set_default(subscriber);
    let h = text_harness();
    for op in [Operation::NormalizeScan, Operation::Chunk] {
        let (status, value) = call(&h, op, &request(op, options(op))).await;
        assert_eq!(status, StatusCode::OK, "{value}");
    }
    let logs = String::from_utf8(captured.0.lock().unwrap().clone()).unwrap();
    assert!(logs.contains("normalize-scan finished"));
    assert!(logs.contains("chunk finished"));
    assert!(logs.contains("\"dlp_findings\":3"));
    assert!(logs.contains("\"strategy\":\"heading_aware\""));
    assert!(logs.contains(DOC));
    for leaked in [
        SECRET_TEXT,
        SSN,
        "Payroll",
        "Intro",
        "uploads/",
        "docproc/base",
        "-rust-input.json",
    ] {
        assert!(!logs.contains(leaked), "log leaked {leaked}");
    }
}
