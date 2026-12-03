//! Fakes for the extraction tests: a PDF source that accepts `%PDF` bytes (PDFium is not
//! installed on developer machines; `crates/pdf/tests/pdfium_parity.rs` runs it where it is).
//!
//! `%PDF-enc...` is encrypted, anything without `%PDF` malformed. A document has three pages
//! (a title and a ruled 2 x 2 table, a paragraph, an empty page), ten with `%PDF-long`;
//! `%PDF-rotated` turns page 2 by 90 degrees (the document routes to Python).
#![allow(clippy::unwrap_used, dead_code)]

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use docproc_api::executor::ServiceExecutor;
use docproc_api::extract_operation;
use docproc_core::extract::geometry::{Glyph, PathItem, PathShape, Rect};
use docproc_core::extract::PageGeometry;
use docproc_core::Operation;
use docproc_pdf::{OpenError, PageError, PdfPages, PdfSource};
use docproc_telemetry::Metrics;
use serde_json::{json, Value};

use super::{body, claims, harness, post, prefix, send, token, Harness, ORG};

pub const TABLE_TEXT: &str = "Confidential";
pub const PARAGRAPH: &str = "Quarterly figures stay inside the organization at all times.";

#[derive(Debug, Default)]
pub struct FakePdf {
    pub reads: AtomicUsize,
    pub delay_ms: u64,
}

struct FakeDoc<'a> {
    source: &'a FakePdf,
    pages: u32,
    rotated: bool,
}

fn run(text: &str, x: f64, y: f64, size: f64) -> Vec<Glyph> {
    let advance = size * 0.5;
    text.chars()
        .enumerate()
        .map(|(i, c)| Glyph(c, x + advance * i as f64, y, advance, size, 1.0, -0.25))
        .collect()
}

fn table_page() -> PageGeometry {
    let mut glyphs = run("Report title", 72.0, 60.0, 14.0);
    for (r, row) in [[TABLE_TEXT, "Orders"], ["North", "48"]].iter().enumerate() {
        for (c, cell) in row.iter().enumerate() {
            glyphs.extend(run(
                cell,
                78.0 + 110.0 * c as f64,
                118.0 + 28.0 * r as f64,
                10.0,
            ));
        }
    }
    let mut paths = Vec::new();
    for r in 0..2 {
        for c in 0..2 {
            let x = 72.0 + 110.0 * f64::from(c);
            let y = 100.0 + 28.0 * f64::from(r);
            let rect = Rect::new(x, y, x + 110.0, y + 28.0);
            paths.push(PathShape {
                rect,
                closed: false,
                items: vec![PathItem::Rect { r: rect }],
            });
        }
    }
    PageGeometry {
        width: 612.0,
        height: 792.0,
        glyphs,
        paths,
        ..PageGeometry::default()
    }
}

impl PdfPages for FakeDoc<'_> {
    fn page_count(&self) -> u32 {
        self.pages
    }

    fn geometry(&self, page_number: u32) -> Result<PageGeometry, PageError> {
        self.source.reads.fetch_add(1, Ordering::SeqCst);
        std::thread::sleep(Duration::from_millis(self.source.delay_ms));
        Ok(match page_number {
            1 => table_page(),
            2 => PageGeometry {
                width: 612.0,
                height: 792.0,
                rotation: if self.rotated { 90 } else { 0 },
                glyphs: run(PARAGRAPH, 72.0, 100.0, 11.0),
                ..PageGeometry::default()
            },
            _ => PageGeometry {
                width: 612.0,
                height: 792.0,
                ..PageGeometry::default()
            },
        })
    }
}

impl PdfSource for FakePdf {
    fn open<'a>(&'a self, pdf: &'a [u8]) -> Result<Box<dyn PdfPages + 'a>, OpenError> {
        if pdf.starts_with(b"%PDF-enc") {
            return Err(OpenError::Encrypted);
        }
        if !pdf.starts_with(b"%PDF") {
            return Err(OpenError::Malformed);
        }
        Ok(Box::new(FakeDoc {
            source: self,
            pages: if pdf.starts_with(b"%PDF-long") { 10 } else { 3 },
            rotated: pdf.starts_with(b"%PDF-rotated"),
        }))
    }
}

pub fn extract_harness(source: Arc<FakePdf>, overrides: &[(&'static str, &str)]) -> Harness {
    let metrics = Metrics::new("test").unwrap();
    let operation = extract_operation(source, 1, metrics.clone());
    let executor = ServiceExecutor::new(None).with_extract(operation);
    let mut h = harness(Arc::new(executor), overrides);
    // One registry for the request and the extraction metrics, as `run_from_env` wires them.
    h.state.metrics = metrics;
    h
}

pub fn result_key(org: &str) -> String {
    format!("{}/docproc/base/pdf-rust.json", prefix(org))
}

pub fn extract_body(options: Value) -> Value {
    let mut request = body(ORG);
    request["options"] = options;
    request
}

pub fn options() -> Value {
    json!({
        "max_pages": 500,
        "tables": true,
        "images": true,
        "min_chars_per_page": 30,
        "result_key": result_key(ORG),
    })
}

pub fn source_key() -> String {
    format!("{}.pdf", prefix(ORG))
}

pub async fn call(h: &Harness, request: &Value) -> (axum::http::StatusCode, Value) {
    let auth = token(&claims(Operation::Extract));
    let (status, value, _) = send(&h.state, post(Operation::Extract, Some(&auth), request)).await;
    (status, value)
}
