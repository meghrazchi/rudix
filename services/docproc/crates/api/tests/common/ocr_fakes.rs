//! Fakes for the OCR tests: a rasterizer that accepts `%PDF` bytes with three pages, and a
//! recognizer that counts its calls.
#![allow(clippy::unwrap_used, dead_code)]

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use docproc_api::config::OcrConfig;
use docproc_api::executor::ServiceExecutor;
use docproc_api::ocr_operation;
use docproc_core::Operation;
use docproc_ocr::{
    OpenError, PageImage, RasterDocument, Rasterizer, Recognition, RecognizeError, Recognizer,
    RenderError,
};
use docproc_telemetry::Metrics;
use serde_json::{json, Value};

use super::{body, claims, harness, post, prefix, send, token, Harness, ORG};

pub const PAGE_TEXT: &str = "Confidential quarterly figures";

/// A "PDF" is accepted when it starts with `%PDF`; it has three letter-size pages.
#[derive(Debug)]
pub struct FakePdf;

pub struct FakeDoc;

impl RasterDocument for FakeDoc {
    fn page_count(&self) -> u32 {
        3
    }

    fn page_size(&self, _page: u32) -> Result<(f32, f32), RenderError> {
        Ok((612.0, 792.0))
    }

    fn render(&self, page: u32, _width: u32, _height: u32) -> Result<PageImage, RenderError> {
        Ok(PageImage {
            width: 1,
            height: 1,
            pixels: vec![u8::try_from(page).unwrap()],
        })
    }
}

impl Rasterizer for FakePdf {
    fn open<'a>(&'a self, pdf: &'a [u8]) -> Result<Box<dyn RasterDocument + 'a>, OpenError> {
        if pdf.starts_with(b"%PDF") {
            Ok(Box::new(FakeDoc))
        } else {
            Err(OpenError)
        }
    }
}

#[derive(Debug, Default)]
pub struct CountingRecognizer {
    pub calls: AtomicUsize,
    pub delay_ms: u64,
    /// The first this many calls fail (`recognize_failed`).
    pub fail_calls: AtomicUsize,
}

impl Recognizer for CountingRecognizer {
    fn recognize(
        &self,
        image: &PageImage,
        languages: &str,
        _dpi: u32,
    ) -> Result<Recognition, RecognizeError> {
        self.calls.fetch_add(1, Ordering::SeqCst);
        std::thread::sleep(Duration::from_millis(self.delay_ms));
        let failing = self
            .fail_calls
            .fetch_update(Ordering::SeqCst, Ordering::SeqCst, |left| {
                left.checked_sub(1)
            });
        if failing.is_ok() {
            return Err(RecognizeError);
        }
        Ok(Recognition {
            text: format!("{PAGE_TEXT} page {} ({languages})\n", image.pixels[0]),
            mean_confidence: 87,
        })
    }
}

pub fn ocr_config(threads: usize) -> OcrConfig {
    OcrConfig {
        pdfium_library: None,
        tessdata_prefix: None,
        languages: vec!["eng".into(), "deu".into()],
        threads,
    }
}

pub fn ocr_harness(
    recognizer: Arc<CountingRecognizer>,
    overrides: &[(&'static str, &str)],
) -> Harness {
    let metrics = Metrics::new("test").unwrap();
    let operation = ocr_operation(
        &ocr_config(2),
        Arc::new(FakePdf),
        recognizer,
        |_| true,
        metrics.clone(),
    );
    let mut h = harness(Arc::new(ServiceExecutor::new(operation)), overrides);
    // One registry for the request and the OCR metrics, as `run_from_env` wires them.
    h.state.metrics = metrics;
    h
}

pub fn result_key(org: &str) -> String {
    format!("{}/docproc/base/ocr-rust.json", prefix(org))
}

pub fn ocr_body(options: Value) -> Value {
    let mut request = body(ORG);
    request["options"] = options;
    request
}

pub fn options() -> Value {
    json!({
        "pages": [2, 1, 9],
        "languages": "eng+deu",
        "dpi": 300,
        "max_pages": 100,
        "page_timeout_ms": 60_000,
        "result_key": result_key(ORG),
    })
}

pub async fn call(h: &Harness, request: &Value) -> (axum::http::StatusCode, Value) {
    let auth = token(&claims(Operation::Ocr));
    let (status, value, _) = send(&h.state, post(Operation::Ocr, Some(&auth), request)).await;
    (status, value)
}
