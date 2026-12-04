//! Exact parity with the Python text stages (R15-06).
//!
//! `fixtures/python_parity.json` holds inputs and the outputs the Python implementation
//! produces for them (`backend/scripts/docproc_text_parity.py fixtures`; the backend test
//! `test_docproc_text_patterns_r15_06.py` fails when the Python outputs change without this file).
//! Every cleaned page, statistic, language result, DLP count, and chunk (index, page, token
//! count, text hash, section path, block type) must be equal.

use docproc_core::ocr::options::hex;
use docproc_text::chunk::{chunk_pages, ChunkOptions, Strategy};
use docproc_text::document::InputPage;
use docproc_text::scan::{normalize_scan, ScanOptions};
use docproc_text::tokenizer::Tokenizer;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

const FIXTURE: &str = include_str!("fixtures/python_parity.json");

fn sha256(text: &str) -> String {
    hex(&Sha256::digest(text.as_bytes()))
}

fn pages(case: &Value) -> Vec<InputPage> {
    serde_json::from_value(case["pages"].clone()).unwrap_or_default()
}

fn usize_of(value: &Value) -> usize {
    value
        .as_u64()
        .and_then(|n| usize::try_from(n).ok())
        .unwrap_or(0)
}

fn cases() -> Vec<Value> {
    let fixture: Value = serde_json::from_str(FIXTURE).unwrap_or(Value::Null);
    fixture["cases"].as_array().cloned().unwrap_or_default()
}

#[test]
fn the_fixture_has_edge_and_corpus_cases() {
    let cases = cases();
    assert!(cases.len() >= 20);
    assert!(cases
        .iter()
        .any(|c| c["name"].as_str().is_some_and(|n| n.starts_with("corpus:"))));
}

#[test]
fn normalize_scan_matches_python() {
    for case in cases() {
        let name = case["name"].as_str().unwrap_or_default();
        let result = normalize_scan(
            &pages(&case),
            ScanOptions {
                language: true,
                dlp: true,
            },
        );
        let expected = &case["clean"];
        let actual_pages: Vec<Value> = result
            .pages
            .iter()
            .map(|p| {
                json!({
                    "page_number": p.page_number,
                    "char_count": p.char_count,
                    "text_sha256": sha256(&p.text),
                })
            })
            .collect();
        assert_eq!(
            Value::from(actual_pages),
            expected["pages"],
            "{name}: pages"
        );
        assert_eq!(
            serde_json::to_value(result.stats).unwrap_or_default(),
            expected["stats"],
            "{name}: stats"
        );
        let language = result
            .language
            .map(|l| json!({"code": l.code, "confidence": l.confidence}));
        assert_eq!(
            language.unwrap_or_default(),
            expected["language"],
            "{name}: language"
        );
        assert_eq!(
            serde_json::to_value(result.dlp).unwrap_or_default(),
            expected["dlp"],
            "{name}: dlp"
        );
    }
}

#[test]
fn chunks_match_python() {
    let mut compared = 0;
    for case in cases() {
        let name = case["name"].as_str().unwrap_or_default();
        let input = if case["chunk_input"] == "raw" {
            pages(&case)
        } else {
            normalize_scan(
                &pages(&case),
                ScanOptions {
                    language: false,
                    dlp: false,
                },
            )
            .pages
            .into_iter()
            .map(|p| InputPage {
                page_number: p.page_number,
                text: p.text,
            })
            .collect()
        };
        for config in case["chunks"].as_array().cloned().unwrap_or_default() {
            let strategy = config["strategy"].as_str().and_then(Strategy::parse);
            let tokenizer = config["encoding"].as_str().and_then(Tokenizer::named);
            assert!(
                strategy.is_some() && tokenizer.is_some(),
                "{name}: fixture config"
            );
            let (Some(strategy), Some(tokenizer)) = (strategy, tokenizer) else {
                continue;
            };
            let options = ChunkOptions::new(
                strategy,
                usize_of(&config["chunk_size_tokens"]),
                usize_of(&config["chunk_overlap_tokens"]),
                usize_of(&config["min_tokens"]),
                tokenizer,
            );
            let actual: Vec<Value> = chunk_pages(&input, &options)
                .iter()
                .map(|c| {
                    json!({
                        "chunk_index": c.chunk_index,
                        "page_number": c.page_number,
                        "token_count": c.token_count,
                        "text_sha256": sha256(&c.text),
                        "section_path": c.section_path,
                        "block_type": c.block_type,
                    })
                })
                .collect();
            assert_eq!(
                Value::from(actual),
                config["chunks"],
                "{name}: {} {} {}",
                strategy.as_str(),
                options.chunk_size,
                tokenizer.name()
            );
            compared += 1;
        }
    }
    assert!(compared > 100);
}
