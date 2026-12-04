//! cargo-fuzz target `pdf` (R15-07): PDFium through the service's reader and rasterizer when
//! `DOCPROC_PDFIUM_LIBRARY` is set (the fuzz workflow installs the pinned release), else the
//! header check that runs before PDFium. The body is `docproc_fuzzing::targets::pdf`.
#![no_main]

use std::sync::OnceLock;

use docproc_fuzzing::targets::{pdf, PdfTarget};
use libfuzzer_sys::fuzz_target;

static TARGET: OnceLock<Option<PdfTarget>> = OnceLock::new();

fuzz_target!(|data: &[u8]| pdf(TARGET.get_or_init(PdfTarget::from_env).as_ref(), data));
