//! PDF extraction with PDFium on the R15-01 corpus against the Python goldens (R15-05).
//!
//! Needs the PDFium library: set `DOCPROC_PDFIUM_LIBRARY` to its path (the image has it at
//! `/opt/pdfium/lib/libpdfium.so`). Without it the test prints a skip note and passes;
//! developer machines and the CI test job do not install PDFium. The analysis alone is
//! checked against the goldens on MuPDF geometry by `examples/extract_parity.rs`; this test
//! adds the reader: page counts, typed open errors, and (printed, for the parity record)
//! how many pages give the Python blocks and tables.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;
use std::sync::Arc;

use docproc_core::extract::PageOptions;
use docproc_core::ocr::options::hex;
use docproc_core::ocr::quality::python_strip;
use docproc_pdf::{bind_pdfium, ExtractEngine, ExtractJob, OpenError, PdfiumSource};
use serde_json::Value;
use sha2::{Digest, Sha256};

fn corpus() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../../backend/tests/fixtures/docproc_corpus")
}

fn job() -> ExtractJob {
    ExtractJob {
        max_pages: 500,
        requested_max_pages: 500,
        page: PageOptions {
            min_chars_per_page: 30,
            tables: true,
            images: true,
            whitespace_tables: false,
        },
    }
}

// One test: PDFium binds once per process.
#[test]
fn corpus_pdfs_match_the_python_goldens() {
    let Some(library) = std::env::var_os("DOCPROC_PDFIUM_LIBRARY") else {
        eprintln!("skipped: DOCPROC_PDFIUM_LIBRARY is not set");
        return;
    };
    let pdfium = bind_pdfium(Path::new(&library)).expect("PDFium binds");
    let engine = ExtractEngine::new(Arc::new(PdfiumSource::new(pdfium)), 4).unwrap();
    let cancel = AtomicBool::new(false);
    for (name, expected) in [
        ("hostile_encrypted.pdf", OpenError::Encrypted),
        ("hostile_garbage.pdf", OpenError::Malformed),
        ("hostile_header_only.pdf", OpenError::Malformed),
        ("hostile_empty.pdf", OpenError::Malformed),
    ] {
        let pdf = std::fs::read(corpus().join("files").join(name)).unwrap();
        assert_eq!(
            engine.run(&pdf, &job(), &cancel).err(),
            Some(expected),
            "{name}"
        );
    }
    let (mut pages, mut pages_equal, mut tables_equal) = (0, 0, 0);
    for name in [
        "text_en_3p.pdf",
        "text_de_2p.pdf",
        "text_es_2p.pdf",
        "text_fr_2p.pdf",
        "layout_multicolumn_2p.pdf",
        "layout_tables_2p.pdf",
        "mixed_native_scan_3p.pdf",
        "scan_en_3p.pdf",
        "large_text_200p.pdf",
    ] {
        let pdf = std::fs::read(corpus().join("files").join(name)).unwrap();
        let golden: Value = serde_json::from_slice(
            &std::fs::read(corpus().join("golden").join(format!("{name}.json"))).unwrap(),
        )
        .unwrap();
        let advanced = &golden["advanced"];
        let run = engine.run(&pdf, &job(), &cancel).expect(name);
        assert_eq!(
            u64::from(run.page_count),
            advanced["page_count"].as_u64().unwrap(),
            "{name}"
        );
        for (page, expected) in run.pages.iter().zip(advanced["pages"].as_array().unwrap()) {
            pages += 1;
            assert!(page.warning.is_none(), "{name} page {}", page.page_number);
            let ours: Vec<String> = page
                .text_blocks
                .iter()
                .map(|b| hex(&Sha256::digest(python_strip(&b.text).as_bytes())))
                .collect();
            let theirs: Vec<&str> = expected["text_blocks"]
                .as_array()
                .unwrap()
                .iter()
                .map(|b| b["text_sha256"].as_str().unwrap())
                .collect();
            pages_equal += usize::from(ours == theirs);
            let markdown: Vec<&str> = page.tables.iter().map(|t| t.markdown.as_str()).collect();
            let golden_markdown: Vec<&str> = expected["tables"]
                .as_array()
                .unwrap()
                .iter()
                .map(|t| t["markdown"].as_str().unwrap())
                .collect();
            tables_equal += usize::from(!markdown.is_empty() && markdown == golden_markdown);
        }
    }
    println!("pdfium parity: pages with the Python blocks {pages_equal} of {pages}, pages with the Python tables {tables_equal}");
}
