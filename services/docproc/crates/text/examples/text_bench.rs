//! Local CPU timing of the text stages on the parity fixture's corpus cases (R15-06).
//!
//! ```text
//! cargo run --release -p docproc-text --example text_bench -- [repeat]
//! ```
//!
//! Times the same work as `backend/scripts/docproc_text_parity.py bench`: normalization,
//! language detection, and DLP over each case (`normalize_scan`), then each ported strategy
//! at the corpus parameters (700 / 120 tokens, cl100k_base) over the cleaned pages. Prints the
//! median of `repeat` runs (default 5) after one warm-up run. In-process time only: no HTTP,
//! object storage, or JSON (de)serialization, so it is the CPU part of a job, not its latency.

use std::time::Instant;

use docproc_text::chunk::{chunk_pages, ChunkOptions, Strategy};
use docproc_text::document::InputPage;
use docproc_text::scan::{normalize_scan, ScanOptions};
use docproc_text::tokenizer::Tokenizer;
use serde_json::{json, Value};

const FIXTURE: &str = include_str!("../tests/fixtures/python_parity.json");
const STRATEGIES: [&str; 6] = [
    "token_recursive",
    "token_fixed",
    "paragraph_recursive",
    "sentence_window",
    "page_aware",
    "heading_aware",
];
// The corpus parameters; `min_tokens` as `ChunkingService` derives it (min(32, size / 8)).
const SIZE: usize = 700;
const OVERLAP: usize = 120;
const MIN_TOKENS: usize = 32;

fn corpus_inputs() -> Vec<Vec<InputPage>> {
    let fixture: Value = serde_json::from_str(FIXTURE).unwrap_or(Value::Null);
    fixture["cases"]
        .as_array()
        .cloned()
        .unwrap_or_default()
        .into_iter()
        .filter(|case| {
            case["name"]
                .as_str()
                .is_some_and(|n| n.starts_with("corpus:"))
        })
        .map(|case| serde_json::from_value(case["pages"].clone()).unwrap_or_default())
        .collect()
}

fn run_once(inputs: &[Vec<InputPage>], options: &[ChunkOptions]) -> (f64, f64, usize) {
    let mut scan_seconds = 0.0;
    let mut chunk_seconds = 0.0;
    let mut chunks = 0;
    for pages in inputs {
        let started = Instant::now();
        let scan = normalize_scan(
            pages,
            ScanOptions {
                language: true,
                dlp: true,
            },
        );
        scan_seconds += started.elapsed().as_secs_f64();
        let cleaned: Vec<InputPage> = scan
            .pages
            .into_iter()
            .map(|p| InputPage {
                page_number: p.page_number,
                text: p.text,
            })
            .collect();
        for option in options {
            let started = Instant::now();
            chunks += chunk_pages(&cleaned, option).len();
            chunk_seconds += started.elapsed().as_secs_f64();
        }
    }
    (scan_seconds * 1000.0, chunk_seconds * 1000.0, chunks)
}

fn median(mut values: Vec<f64>) -> f64 {
    values.sort_by(f64::total_cmp);
    let middle = values.len() / 2;
    if values.len() % 2 == 0 {
        (values[middle - 1] + values[middle]) / 2.0
    } else {
        values[middle]
    }
}

fn round2(value: f64) -> f64 {
    (value * 100.0).round() / 100.0
}

fn main() {
    let repeat = std::env::args()
        .nth(1)
        .and_then(|arg| arg.parse::<usize>().ok())
        .unwrap_or(5)
        .max(1);
    let Some(tokenizer) = Tokenizer::named("cl100k_base") else {
        eprintln!("cl100k_base is unavailable");
        std::process::exit(1);
    };
    let options: Vec<ChunkOptions> = STRATEGIES
        .iter()
        .filter_map(|name| Strategy::parse(name))
        .map(|strategy| ChunkOptions::new(strategy, SIZE, OVERLAP, MIN_TOKENS, tokenizer))
        .collect();
    let inputs = corpus_inputs();
    let chars: usize = inputs
        .iter()
        .flatten()
        .map(|p| p.text.chars().count())
        .sum();
    let (_, _, chunks) = run_once(&inputs, &options);
    let runs: Vec<(f64, f64, usize)> = (0..repeat).map(|_| run_once(&inputs, &options)).collect();
    let report = json!({
        "engine": "rust",
        "cases": inputs.len(),
        "chars": chars,
        "chunks": chunks,
        "repeat": repeat,
        "normalize_scan_ms": round2(median(runs.iter().map(|r| r.0).collect())),
        "chunk_six_strategies_ms": round2(median(runs.iter().map(|r| r.1).collect())),
    });
    println!(
        "{}",
        serde_json::to_string_pretty(&report).unwrap_or_default()
    );
}
