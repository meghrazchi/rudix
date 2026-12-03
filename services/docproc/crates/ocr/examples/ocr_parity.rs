//! OCR parity and throughput on the R15-01 corpus, without PDFium (R15-04).
//!
//! The pages are rasterized beforehand by PyMuPDF at the corpus resolution (the same
//! pixels the Python path recognizes), so this measures the Rust recognition pipeline:
//! Tesseract through `leptess` on the engine's thread pool, against the Python goldens.
//! Rasterization parity (PDFium against MuPDF) needs PDFium and is measured in the image.
//!
//! ```text
//! cd backend && .venv/bin/python scripts/docproc_ocr_pages.py <images_dir>
//! # OMP_THREAD_LIMIT=1 when the Tesseract build uses OpenMP (Debian), as the image sets it
//! cd services/docproc && cargo run --release -p docproc-ocr --example ocr_parity -- \
//!     ../../backend/tests/fixtures/docproc_corpus/golden <images_dir> 1 4 8
//! ```
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;
use std::sync::Arc;
use std::time::{Duration, Instant};

use docproc_core::ocr::parity::{cer_threshold, character_error_rate, normalized_cer};
use docproc_core::ocr::OcrPage;
use docproc_ocr::{
    OcrEngine, OcrJob, OpenError, PageImage, RasterDocument, Rasterizer, RenderError,
    TesseractRecognizer,
};
use serde_json::Value;

const DPI: u32 = 300;

/// The header the engine requires before it opens a document (R15-07).
const PDF_HEADER: &str = "%PDF-1.7\n";

/// Serves pre-rendered PGM pages; the "PDF" bytes are a PDF header and the corpus file name.
#[derive(Debug)]
struct Prerendered {
    dir: PathBuf,
}

struct PrerenderedDoc {
    dir: PathBuf,
    name: String,
}

impl PrerenderedDoc {
    fn path(&self, page: u32) -> PathBuf {
        self.dir.join(format!("{}.p{page}.pgm", self.name))
    }
}

/// Width, height, and pixel offset of a binary PGM (`P5 <w> <h> 255` and one whitespace).
fn pgm_header(bytes: &[u8]) -> Option<(u32, u32, usize)> {
    let mut fields = Vec::new();
    let mut start = None;
    for (index, byte) in bytes.iter().enumerate() {
        if byte.is_ascii_whitespace() {
            if let Some(begin) = start.take() {
                fields.push(std::str::from_utf8(&bytes[begin..index]).ok()?);
                if fields.len() == 4 {
                    return Some((fields[1].parse().ok()?, fields[2].parse().ok()?, index + 1));
                }
            }
        } else if start.is_none() {
            start = Some(index);
        }
    }
    None
}

impl RasterDocument for PrerenderedDoc {
    fn page_count(&self) -> u32 {
        10_000
    }

    fn page_size(&self, page: u32) -> Result<(f32, f32), RenderError> {
        let bytes = std::fs::read(self.path(page)).map_err(|_| RenderError)?;
        let (w, h, _) = pgm_header(&bytes).ok_or(RenderError)?;
        let scale = 72.0 / DPI as f32;
        Ok((w as f32 * scale, h as f32 * scale))
    }

    fn render(&self, page: u32, width: u32, height: u32) -> Result<PageImage, RenderError> {
        let bytes = std::fs::read(self.path(page)).map_err(|_| RenderError)?;
        let (_, _, offset) = pgm_header(&bytes).ok_or(RenderError)?;
        Ok(PageImage {
            width,
            height,
            pixels: bytes[offset..].to_vec(),
        })
    }
}

impl Rasterizer for Prerendered {
    fn open<'a>(&'a self, pdf: &'a [u8]) -> Result<Box<dyn RasterDocument + 'a>, OpenError> {
        let text = std::str::from_utf8(pdf).map_err(|_| OpenError)?;
        let name = text.strip_prefix(PDF_HEADER).ok_or(OpenError)?.to_string();
        Ok(Box::new(PrerenderedDoc {
            dir: self.dir.clone(),
            name,
        }))
    }
}

struct Case {
    name: String,
    languages: String,
    pages: Vec<u32>,
    golden: BTreeMap<u32, (String, f64)>,
}

fn cases(golden_dir: &Path) -> Vec<Case> {
    let mut paths: Vec<_> = std::fs::read_dir(golden_dir)
        .unwrap()
        .map(|entry| entry.unwrap().path())
        .collect();
    paths.sort();
    let mut cases = Vec::new();
    for path in paths {
        let data: Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        let ocr = &data["ocr"];
        let Some(pages) = ocr["pages"].as_array().filter(|p| !p.is_empty()) else {
            continue;
        };
        let golden = pages
            .iter()
            .map(|p| {
                (
                    p["page_number"].as_u64().unwrap() as u32,
                    (
                        p["text"].as_str().unwrap_or("").to_string(),
                        p["confidence"].as_f64().unwrap_or(0.0),
                    ),
                )
            })
            .collect();
        cases.push(Case {
            name: data["name"].as_str().unwrap().to_string(),
            languages: ocr["languages"].as_str().unwrap().replace(',', "+"),
            pages: ocr["candidate_pages"]
                .as_array()
                .unwrap()
                .iter()
                .map(|p| p.as_u64().unwrap() as u32)
                .collect(),
            golden,
        });
    }
    cases
}

fn quality(confidence: f64) -> &'static str {
    if confidence >= 0.7 {
        "high"
    } else if confidence >= 0.4 {
        "medium"
    } else {
        "low"
    }
}

fn run(engine: &OcrEngine, case: &Case) -> Vec<OcrPage> {
    let job = OcrJob {
        pages: case.pages.clone(),
        languages: case.languages.clone(),
        dpi: DPI,
        page_timeout: Duration::from_secs(120),
        max_page_pixels: 40_000_000,
        max_in_flight: engine.threads(),
    };
    engine.run(
        format!("{PDF_HEADER}{}", case.name).as_bytes(),
        &job,
        &AtomicBool::new(false),
    )
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let golden_dir = PathBuf::from(&args[1]);
    let images = PathBuf::from(&args[2]);
    let threads: Vec<usize> = args[3..].iter().map(|t| t.parse().unwrap()).collect();
    let cases = cases(&golden_dir);
    let rasterizer = Arc::new(Prerendered { dir: images });
    let recognizer = Arc::new(TesseractRecognizer::new(None));
    let total_pages: usize = cases.iter().map(|c| c.pages.len()).sum();

    // Parity, from a single-thread run (the results do not depend on the pool size).
    let engine = OcrEngine::new(rasterizer.clone(), recognizer.clone(), 1).unwrap();
    println!("| File | Page | Languages | Normalized CER | Raw CER | Threshold | Density conf. (Python / Rust) | Quality (Python / Rust) | Tesseract conf. |");
    println!("|---|---|---|---|---|---|---|---|---|");
    let mut worst: BTreeMap<String, f64> = BTreeMap::new();
    let mut quality_mismatch = 0;
    let mut exact = 0;
    for case in &cases {
        for page in run(&engine, case) {
            let (expected, python_conf) = &case.golden[&page.page_number];
            let cer = normalized_cer(expected, &page.text);
            let raw = character_error_rate(expected, &page.text);
            let entry = worst.entry(case.languages.clone()).or_insert(0.0);
            *entry = entry.max(cer);
            if *expected == page.text {
                exact += 1;
            }
            if quality(*python_conf) != quality(page.confidence) {
                quality_mismatch += 1;
            }
            println!(
                "| {} | {} | {} | {:.4} | {:.4} | {} | {:.3} / {:.3} | {} / {} | {} |",
                case.name,
                page.page_number,
                case.languages,
                cer,
                raw,
                cer_threshold(&case.languages),
                python_conf,
                page.confidence,
                quality(*python_conf),
                quality(page.confidence),
                page.tesseract_confidence
                    .map_or(format!("{:?}", page.warning), |c| format!("{c:.2}")),
            );
        }
    }
    println!();
    for (languages, cer) in &worst {
        println!(
            "worst normalized CER {languages}: {cer:.4} (threshold {}, {})",
            cer_threshold(languages),
            if *cer <= cer_threshold(languages) {
                "pass"
            } else {
                "FAIL"
            }
        );
    }
    println!("OcrQualityStatus mismatches: {quality_mismatch} of {total_pages} pages");
    println!("Pages with text identical to the golden: {exact} of {total_pages}");
    println!();
    let largest = cases.iter().max_by_key(|c| c.pages.len()).unwrap();
    println!(
        "| Pool threads | Corpus pages | Corpus wall (s) | Corpus pages/s | {} wall (s) | {} pages/s |",
        largest.name, largest.name
    );
    println!("|---|---|---|---|---|---|");
    for count in threads {
        let engine = OcrEngine::new(rasterizer.clone(), recognizer.clone(), count).unwrap();
        // Warm the per-thread Tesseract instances, as a long-running service has them.
        for case in &cases {
            run(&engine, case);
        }
        let started = Instant::now();
        for case in &cases {
            run(&engine, case);
        }
        let wall = started.elapsed().as_secs_f64();
        let started = Instant::now();
        run(&engine, largest);
        let one = started.elapsed().as_secs_f64();
        println!(
            "| {count} | {total_pages} | {wall:.3} | {:.1} | {one:.3} | {:.1} |",
            total_pages as f64 / wall,
            largest.pages.len() as f64 / one
        );
    }
}
