//! OCR log safety (R15-04): the job log carries IDs, page counts, and durations, never page
//! text, the result key, or the object key. Its own test binary (see `logs.rs`).
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::io::Write as _;
use std::sync::{Arc, Mutex};

use common::ocr_fakes::*;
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

#[tokio::test(flavor = "current_thread")]
async fn ocr_logs_never_carry_page_text_or_keys() {
    let captured = Captured::default();
    let subscriber = tracing_subscriber::fmt()
        .json()
        .with_writer(captured.clone())
        .with_max_level(tracing::Level::DEBUG)
        .finish();
    let _guard = tracing::subscriber::set_default(subscriber);
    let h = ocr_harness(Arc::new(CountingRecognizer::default()), &[]);
    let (status, _) = call(&h, &ocr_body(options())).await;
    assert_eq!(status, axum::http::StatusCode::OK);
    let mut out = Vec::new();
    out.write_all(&captured.0.lock().unwrap()).unwrap();
    let logs = String::from_utf8(out).unwrap();
    assert!(logs.contains("ocr finished"));
    assert!(logs.contains("\"pages_completed\":2"));
    assert!(logs.contains(DOC));
    for leaked in [PAGE_TEXT, "uploads/", "docproc/base", "eng+deu"] {
        assert!(!logs.contains(leaked), "log leaked {leaked}");
    }
}
