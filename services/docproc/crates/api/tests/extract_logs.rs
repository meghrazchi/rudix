//! Extraction log safety (R15-05): the job log carries IDs, counts, and durations, never
//! block or table text, the result key, or the object key. Its own test binary (see
//! `logs.rs`).
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::sync::{Arc, Mutex};

use common::extract_fakes::*;
use common::*;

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

#[test]
fn a_pool_that_does_not_start_turns_extraction_off() {
    let captured = Captured::default();
    let subscriber = tracing_subscriber::fmt()
        .json()
        .with_writer(captured.clone())
        .finish();
    let _guard = tracing::subscriber::set_default(subscriber);
    let metrics = docproc_telemetry::Metrics::new("test").unwrap();
    let off = docproc_api::extract_operation_from(Err(docproc_pdf::PoolError), metrics.clone());
    assert!(off.is_none());
    let logs = String::from_utf8(captured.0.lock().unwrap().clone()).unwrap();
    assert!(logs.contains("extract disabled: the analysis pool did not start"));
    let engine = docproc_pdf::ExtractEngine::new(Arc::new(FakePdf::default()), 1);
    assert!(docproc_api::extract_operation_from(engine, metrics).is_some());
}

#[tokio::test(flavor = "current_thread")]
async fn extract_logs_never_carry_text_or_keys() {
    let captured = Captured::default();
    let subscriber = tracing_subscriber::fmt()
        .json()
        .with_writer(captured.clone())
        .with_max_level(tracing::Level::DEBUG)
        .finish();
    let _guard = tracing::subscriber::set_default(subscriber);
    let h = extract_harness(Arc::new(FakePdf::default()), &[]);
    let (status, _) = call(&h, &extract_body(options())).await;
    assert_eq!(status, axum::http::StatusCode::OK);
    h.store.insert(&source_key(), b"%PDF-enc");
    let (status, _) = call(&h, &extract_body(options())).await;
    assert_eq!(status, axum::http::StatusCode::UNPROCESSABLE_ENTITY);
    let logs = String::from_utf8(captured.0.lock().unwrap().clone()).unwrap();
    assert!(logs.contains("extract finished"));
    assert!(logs.contains("\"tables\":1"));
    assert!(logs.contains(DOC));
    for leaked in [
        TABLE_TEXT,
        PARAGRAPH,
        "Report title",
        "uploads/",
        "docproc/base",
    ] {
        assert!(!logs.contains(leaked), "log leaked {leaked}");
    }
}
