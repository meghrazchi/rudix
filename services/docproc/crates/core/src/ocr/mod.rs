//! Pure logic of `POST /v1/ocr` (R15-04): options, confidence, result and manifest. The
//! rasterizer and the recognizer (native libraries) live in the `docproc-ocr` crate.

pub mod options;
pub mod parity;
pub mod quality;
pub mod result;

pub use options::{OcrOptionError, OcrOptions};
pub use result::{DocumentStatus, OcrDocument, OcrPage, PageStatus, PageWarning};
