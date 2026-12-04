//! The hostile PDF seeds through PDFium (R15-07): forms nested past `MAX_FORM_DEPTH` and a
//! page with more than `MAX_PAGE_IMAGES` images route the document to Python
//! (`page_too_complex`) instead of being walked, and mutations of every PDF seed run through
//! the reader and the rasterizer without a panic.
//!
//! Needs the PDFium library: set `DOCPROC_PDFIUM_LIBRARY` (the image has it at
//! `/opt/pdfium/lib/libpdfium.so`). Without it the test prints a skip note and passes, as the
//! other PDFium tests do; the fuzz workflow installs PDFium and runs it.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::sync::atomic::AtomicBool;
use std::sync::Arc;

use docproc_core::extract::{PageOptions, RouteReason};
use docproc_fuzzing::mutate::{mutate, Rng};
use docproc_fuzzing::{seeds, targets};
use docproc_pdf::{bind_pdfium, ExtractEngine, ExtractJob, PdfiumSource};

// One test, one bind: pdfium-render keeps its bindings in a process-global cell and allows
// one bind per process, so the engine below and the fuzz target share the same handle.
#[test]
fn hostile_seeds_route_to_python_and_mutations_do_not_panic() {
    let Some(library) = std::env::var_os("DOCPROC_PDFIUM_LIBRARY") else {
        eprintln!("skipped: DOCPROC_PDFIUM_LIBRARY is not set");
        return;
    };
    let pdfium = bind_pdfium(std::path::Path::new(&library)).expect("PDFium binds");
    let engine = ExtractEngine::new(Arc::new(PdfiumSource::new(pdfium.clone())), 2).unwrap();
    let job = ExtractJob {
        max_pages: 4,
        requested_max_pages: 4,
        page: PageOptions {
            min_chars_per_page: 30,
            tables: true,
            images: true,
            whitespace_tables: false,
        },
    };
    for (name, pdf) in seeds::hostile_pdfs() {
        let run = engine
            .run(&pdf, &job, &AtomicBool::new(false))
            .unwrap_or_else(|_| panic!("{name} opens"));
        assert_eq!(run.page_count, 1, "{name}");
        assert!(
            run.pages[0].route.contains(&RouteReason::PageTooComplex),
            "{name}: {:?}",
            run.pages[0].route
        );
    }
    let plain = engine
        .run(&seeds::text_pdf(), &job, &AtomicBool::new(false))
        .unwrap();
    assert!(plain.pages[0].route.is_empty());
    let target = targets::PdfTarget::from_pdfium(pdfium).expect("target over the same binding");
    let mut rng = Rng::new(15_07);
    for seed in seeds::pdf() {
        targets::pdf(Some(&target), &seed);
        for _ in 0..50 {
            targets::pdf(Some(&target), &mutate(&seed, &mut rng));
        }
    }
}
