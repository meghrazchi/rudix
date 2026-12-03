//! PDF extraction for rudix-docproc (R15-05): PDFium reads each page's glyphs, paths, and
//! images ([`PageGeometry`]); the analysis (`docproc_core::extract`) turns them into blocks,
//! tables, and classification inputs on a bounded thread pool.
//!
//! PDFium sits behind [`PdfSource`], so the page pipeline ([`ExtractEngine`]) is tested
//! without it. PDFium is bound at run time ([`pdfium::bind_pdfium`]) and shared with the OCR
//! rasterizer; when it is missing the service still starts and `/v1/extract` answers
//! `not_implemented`, so the backend falls back to the Python path.

pub mod engine;
pub mod pdfium;

use std::fmt;

use docproc_core::extract::PageGeometry;

pub use engine::{ExtractEngine, ExtractJob, ExtractRun, PoolError};
pub use pdfium::{bind_pdfium, BindError, PdfiumSource};
/// The bound library, shared with the OCR rasterizer.
pub use pdfium_render::prelude::Pdfium;

/// The most glyphs read from one page; beyond it the page routes the document to Python.
pub const MAX_PAGE_GLYPHS: usize = 200_000;
/// The most path segments read from one page; beyond it the page routes to Python.
pub const MAX_PAGE_SEGMENTS: usize = 200_000;
/// The most image objects read from one page; beyond it the page routes to Python.
pub const MAX_PAGE_IMAGES: usize = 10_000;
/// The deepest form XObject nesting walked on one page; deeper forms route to Python
/// instead of relying on PDFium's own nesting limit.
pub const MAX_FORM_DEPTH: usize = 16;

/// Why a document could not be opened. No library message is kept.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OpenError {
    /// The document needs a password (`PDF_ENCRYPTED` in the backend).
    Encrypted,
    /// Not a PDF, or too damaged to open (`TEXT_EXTRACTION_FAILED` in the backend, after
    /// the Python path, which repairs more files, has tried).
    Malformed,
}

/// A page could not be read. No detail is kept.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PageError;

/// One open document.
pub trait PdfPages {
    /// Number of pages.
    fn page_count(&self) -> u32;
    /// The geometry of a 1-based page.
    fn geometry(&self, page_number: u32) -> Result<PageGeometry, PageError>;
}

/// Opens documents. Pages are read on one thread per job (PDFium is not thread safe);
/// the analysis runs on the pool.
pub trait PdfSource: Send + Sync + fmt::Debug {
    /// Opens `pdf`.
    fn open<'a>(&'a self, pdf: &'a [u8]) -> Result<Box<dyn PdfPages + 'a>, OpenError>;
}
