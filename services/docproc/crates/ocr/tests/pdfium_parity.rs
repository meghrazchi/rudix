//! End-to-end OCR (PDFium + Tesseract) on the R15-01 corpus against the Python goldens.
//!
//! Needs the PDFium library: set `DOCPROC_PDFIUM_LIBRARY` to its path (the image has it at
//! `/opt/pdfium/lib/libpdfium.so`). Without it the test prints a skip note and passes;
//! developer machines and the CI test job do not install PDFium.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;
use std::sync::Arc;
use std::time::Duration;

use docproc_core::ocr::parity::{cer_threshold, normalized_cer};
use docproc_core::ocr::{OcrPage, PageStatus, PageWarning};
use docproc_ocr::{OcrEngine, OcrJob, PdfiumRasterizer, TesseractRecognizer};
use serde_json::Value;

fn corpus() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../../backend/tests/fixtures/docproc_corpus")
}

fn engine() -> Option<OcrEngine> {
    let Some(library) = std::env::var_os("DOCPROC_PDFIUM_LIBRARY") else {
        eprintln!("skipped: DOCPROC_PDFIUM_LIBRARY is not set");
        return None;
    };
    let rasterizer = PdfiumRasterizer::bind(Path::new(&library)).expect("PDFium binds");
    let recognizer = TesseractRecognizer::new(std::env::var("DOCPROC_TESSDATA_PREFIX").ok());
    Some(OcrEngine::new(Arc::new(rasterizer), Arc::new(recognizer), 4).unwrap())
}

fn run(engine: &OcrEngine, pdf: &[u8], pages: Vec<u32>, languages: &str) -> Vec<OcrPage> {
    let job = OcrJob {
        pages,
        languages: languages.into(),
        dpi: 300,
        page_timeout: Duration::from_secs(120),
        max_page_pixels: 40_000_000,
        max_in_flight: 4,
    };
    engine.run(pdf, &job, &AtomicBool::new(false))
}

// One test: PDFium binds once per process.
#[test]
fn corpus_scans_match_the_python_goldens() {
    let Some(engine) = engine() else {
        return;
    };
    let recognizer = TesseractRecognizer::new(std::env::var("DOCPROC_TESSDATA_PREFIX").ok());
    let mut checked = 0;
    for name in [
        "scan_en_3p.pdf",
        "large_scan_12p.pdf",
        "mixed_native_scan_3p.pdf",
        "scan_de_1p.pdf",
        "scan_es_1p.pdf",
        "scan_fr_1p.pdf",
    ] {
        let golden: Value = serde_json::from_slice(
            &std::fs::read(corpus().join("golden").join(format!("{name}.json"))).unwrap(),
        )
        .unwrap();
        let ocr = &golden["ocr"];
        let languages = ocr["languages"].as_str().unwrap().replace(',', "+");
        if !recognizer.check(&languages) {
            eprintln!("skipped {name}: traineddata {languages} is not installed");
            continue;
        }
        let pages: Vec<u32> = ocr["candidate_pages"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| u32::try_from(p.as_u64().unwrap()).unwrap())
            .collect();
        let pdf = std::fs::read(corpus().join("files").join(name)).unwrap();
        let result = run(&engine, &pdf, pages.clone(), &languages);
        let numbers: Vec<u32> = result.iter().map(|p| p.page_number).collect();
        assert_eq!(numbers, pages, "{name}: page order");
        for (page, expected) in result.iter().zip(ocr["pages"].as_array().unwrap()) {
            assert_eq!(
                page.status,
                PageStatus::Completed,
                "{name} p{}",
                page.page_number
            );
            let cer = normalized_cer(expected["text"].as_str().unwrap(), &page.text);
            assert!(
                cer <= cer_threshold(&languages),
                "{name} p{}: normalized CER {cer:.4}",
                page.page_number
            );
            checked += 1;
        }
    }
    assert!(checked > 0, "no corpus page was checked");
    let garbage = std::fs::read(corpus().join("files/hostile_garbage.pdf")).unwrap();
    let failed = run(&engine, &garbage, vec![1], "eng");
    assert_eq!(failed[0].warning, Some(PageWarning::PdfOpenFailed));
}
