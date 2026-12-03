//! PDF extraction parity on the R15-01 corpus (R15-05): runs the page analysis on the
//! geometry `backend/scripts/docproc_pdf_geometry.py` exported with PyMuPDF and compares it
//! with the Python goldens (`advanced`): page count, block text after normalization (SHA-256
//! of the stripped text), block boxes, characters, OCR flags, image counts, table markdown and
//! cell agreement, and the route. Writes each result in the service's result layout to
//! `<out_dir>` (the downstream check, `backend/scripts/docproc_pdf_downstream.py`, chunks
//! them) and times the analysis on pools of 1, 2, 4, and 8 threads.
//!
//! ```text
//! .venv/bin/python scripts/docproc_pdf_geometry.py /tmp/geometry          # from backend/
//! cargo run --release -p docproc-pdf --example extract_parity -- \
//!     /tmp/geometry ../../backend/tests/fixtures/docproc_corpus /tmp/rust-results
//! ```
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::path::{Path, PathBuf};
use std::time::Instant;

use docproc_core::extract::{
    analyze_page, DocumentInfo, ExtractDocument, Page, PageGeometry, PageOptions,
};
use docproc_core::ocr::options::hex;
use docproc_core::ocr::quality::python_strip;
use rayon::prelude::*;
use serde::Deserialize;
use serde_json::Value;
use sha2::{Digest, Sha256};

const MAX_PAGES: u32 = 500;

#[derive(Deserialize)]
struct GeometryFile {
    name: String,
    page_count: u32,
    pages: Vec<PageGeometry>,
}

fn options() -> PageOptions {
    PageOptions {
        min_chars_per_page: 30,
        tables: true,
        images: true,
        whitespace_tables: false,
    }
}

fn sha(text: &str) -> String {
    hex(&Sha256::digest(text.as_bytes()))
}

fn analyse(file: &GeometryFile) -> Vec<Page> {
    let options = options();
    file.pages
        .iter()
        .enumerate()
        .map(|(i, geometry)| analyze_page(i as u32 + 1, geometry, &options))
        .collect()
}

/// The cells of a markdown table, separator row dropped.
fn cells(markdown: &str) -> Vec<Vec<String>> {
    markdown
        .lines()
        .enumerate()
        .filter(|(i, _)| *i != 1)
        .map(|(_, line)| {
            let inner = line.trim().trim_start_matches('|').trim_end_matches('|');
            inner.split(" | ").map(|c| c.trim().to_string()).collect()
        })
        .collect()
}

#[derive(Default)]
struct Totals {
    documents: usize,
    pages: usize,
    pages_equal: usize,
    blocks_golden: usize,
    blocks_equal: usize,
    max_bbox_diff: f64,
    tables_golden: usize,
    tables_rust: usize,
    tables_equal: usize,
    cells_total: usize,
    cells_equal: usize,
    page_count_equal: usize,
}

/// Compares one page; returns whether everything matched.
fn compare_page(page: &Page, golden: &Value, totals: &mut Totals) -> bool {
    let golden_blocks = golden["text_blocks"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let mut ok = page.text_blocks.len() == golden_blocks.len();
    totals.blocks_golden += golden_blocks.len();
    for (block, expected) in page.text_blocks.iter().zip(&golden_blocks) {
        let text = python_strip(&block.text);
        let same = sha(text) == expected["text_sha256"].as_str().unwrap_or_default()
            && text.chars().count() as u64 == expected["chars"].as_u64().unwrap_or(u64::MAX);
        if same {
            totals.blocks_equal += 1;
            for (a, b) in block.bbox.iter().zip(expected["bbox"].as_array().unwrap()) {
                let diff = (a - b.as_f64().unwrap()).abs();
                totals.max_bbox_diff = totals.max_bbox_diff.max(diff);
            }
        }
        ok &= same;
    }
    ok &= page.char_count == golden["char_count"].as_u64().unwrap_or(u64::MAX);
    ok &= page.requires_ocr
        == golden["requires_ocr"]
            .as_bool()
            .unwrap_or(!page.requires_ocr);
    ok &= page.images.len() as u64 == golden["image_blocks"].as_u64().unwrap_or(u64::MAX);
    let golden_tables = golden["tables"].as_array().cloned().unwrap_or_default();
    totals.tables_golden += golden_tables.len();
    totals.tables_rust += page.tables.len();
    ok &= page.tables.len() == golden_tables.len();
    for (table, expected) in page.tables.iter().zip(&golden_tables) {
        let expected_markdown = expected["markdown"].as_str().unwrap_or_default();
        if table.markdown == expected_markdown {
            totals.tables_equal += 1;
        } else {
            ok = false;
        }
        let ours = cells(&table.markdown);
        let theirs = cells(expected_markdown);
        let total = theirs.iter().map(Vec::len).sum::<usize>();
        let equal = ours
            .iter()
            .zip(&theirs)
            .flat_map(|(a, b)| a.iter().zip(b).filter(|(x, y)| x == y))
            .count();
        totals.cells_total += total.max(ours.iter().map(Vec::len).sum());
        totals.cells_equal += equal;
    }
    ok
}

fn write_result(file: &GeometryFile, pages: Vec<Page>, corpus: &Path, out: &Path) -> Vec<String> {
    let source = std::fs::read(corpus.join("files").join(&file.name)).unwrap_or_default();
    let document = ExtractDocument::new(
        pages,
        DocumentInfo {
            page_count: file.page_count,
            max_pages: MAX_PAGES,
            requested_max_pages: MAX_PAGES,
            duration_ms: 0,
            source_sha256: hex(&Sha256::digest(&source)),
            options_digest: "parity".into(),
        },
    );
    std::fs::write(out.join(format!("{}.json", file.name)), document.to_bytes()).unwrap();
    document
        .route
        .iter()
        .map(|r| r.as_str().to_string())
        .collect()
}

fn time_pools(files: &[GeometryFile]) {
    let pages: Vec<&PageGeometry> = files.iter().flat_map(|f| f.pages.iter()).collect();
    let large: Vec<&PageGeometry> = files
        .iter()
        .filter(|f| f.name == "large_text_200p.pdf")
        .flat_map(|f| f.pages.iter())
        .collect();
    let options = options();
    println!("\n| Pool threads | Corpus pages | Corpus wall (ms) | Pages/s | large_text_200p wall (ms) | Pages/s |");
    println!("|---|---|---|---|---|---|");
    for threads in [1, 2, 4, 8] {
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .build()
            .unwrap();
        let run = |set: &[&PageGeometry]| {
            // Best of three, after one warm-up run.
            let mut best = f64::MAX;
            for _ in 0..4 {
                let started = Instant::now();
                let count = pool.install(|| {
                    set.par_iter()
                        .enumerate()
                        .map(|(i, g)| analyze_page(i as u32 + 1, g, &options).text_blocks.len())
                        .sum::<usize>()
                });
                std::hint::black_box(count);
                best = best.min(started.elapsed().as_secs_f64() * 1000.0);
            }
            best
        };
        let all = run(&pages);
        let big = run(&large);
        println!(
            "| {threads} | {} | {all:.1} | {:.0} | {big:.1} | {:.0} |",
            pages.len(),
            pages.len() as f64 / all * 1000.0,
            large.len() as f64 / big * 1000.0,
        );
    }
}

fn main() {
    let args: Vec<PathBuf> = std::env::args().skip(1).map(PathBuf::from).collect();
    let [geometry, corpus, out] = args.as_slice() else {
        panic!("usage: extract_parity <geometry_dir> <corpus_dir> <out_dir>");
    };
    std::fs::create_dir_all(out).unwrap();
    let mut names: Vec<PathBuf> = std::fs::read_dir(geometry)
        .unwrap()
        .map(|e| e.unwrap().path())
        .collect();
    names.sort();
    let files: Vec<GeometryFile> = names
        .iter()
        .map(|p| serde_json::from_slice(&std::fs::read(p).unwrap()).unwrap())
        .collect();
    let mut totals = Totals::default();
    println!(
        "| File | Pages (Rust / golden) | Pages equal | Blocks equal | Tables equal | Route |"
    );
    println!("|---|---|---|---|---|---|");
    for file in &files {
        let golden_path = corpus.join("golden").join(format!("{}.json", file.name));
        let golden: Value = serde_json::from_slice(&std::fs::read(golden_path).unwrap()).unwrap();
        let advanced = &golden["advanced"];
        let pages = analyse(file);
        let before = (totals.blocks_equal, totals.tables_equal);
        totals.documents += 1;
        let golden_pages = advanced["pages"].as_array().cloned().unwrap_or_default();
        let golden_count = advanced["page_count"].as_u64().unwrap_or(0);
        totals.page_count_equal += usize::from(u64::from(file.page_count) == golden_count);
        let mut equal = 0;
        for (page, expected) in pages.iter().zip(&golden_pages) {
            totals.pages += 1;
            if compare_page(page, expected, &mut totals) {
                equal += 1;
            }
        }
        totals.pages_equal += equal;
        let route = write_result(file, pages, corpus, out);
        println!(
            "| {} | {} / {golden_count} | {equal} / {} | {} | {} | {} |",
            file.name,
            file.page_count,
            golden_pages.len(),
            totals.blocks_equal - before.0,
            totals.tables_equal - before.1,
            if route.is_empty() {
                "-".into()
            } else {
                route.join(", ")
            },
        );
    }
    println!(
        "\ndocuments {}, page count equal {}, pages equal {} of {}, blocks equal {} of {}, \
         max block bbox difference {:.2} pt (goldens round to 0.1)",
        totals.documents,
        totals.page_count_equal,
        totals.pages_equal,
        totals.pages,
        totals.blocks_equal,
        totals.blocks_golden,
        totals.max_bbox_diff,
    );
    println!(
        "tables: golden {}, Rust {}, markdown equal {}; cell agreement {} of {} ({:.3})",
        totals.tables_golden,
        totals.tables_rust,
        totals.tables_equal,
        totals.cells_equal,
        totals.cells_total,
        if totals.cells_total == 0 {
            1.0
        } else {
            totals.cells_equal as f64 / totals.cells_total as f64
        },
    );
    time_pools(&files);
}
