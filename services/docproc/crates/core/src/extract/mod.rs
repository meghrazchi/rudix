//! Pure logic of `POST /v1/extract` (R15-05): PDF text blocks, tables, image references,
//! and the page classification inputs, computed from page geometry the way the Python path
//! (`pdf_engine.py`, PyMuPDF) computes them. The PDF reader (PDFium) lives in the
//! `docproc-pdf` crate.
//!
//! - [`layout`]: glyphs to lines and blocks by MuPDF's structured-text rules.
//! - [`edges`], [`ruled`], [`words`]: ruled tables as PyMuPDF's `find_tables` finds them.
//! - [`whitespace`]: unruled (whitespace-grid) table candidates.
//! - [`order`]: a layout reading order of the blocks.
//! - [`page`]: one page; [`result`]: the stored result, manifest, and fingerprint.

pub mod edges;
pub mod geometry;
pub mod layout;
pub mod options;
pub mod order;
pub mod page;
pub mod result;
pub mod ruled;
pub mod whitespace;
pub mod words;

pub use geometry::PageGeometry;
pub use options::{ExtractOptionError, ExtractOptions};
pub use page::{analyze_page, Page, PageOptions, RouteReason};
pub use result::{DocumentInfo, DocumentRoute, ExtractDocument};
