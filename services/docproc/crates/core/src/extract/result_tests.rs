use super::*;
use crate::extract::page::{Block, Detector, Image, Table};

fn info(page_count: u32, max_pages: u32, requested: u32) -> DocumentInfo {
    DocumentInfo {
        page_count,
        max_pages,
        requested_max_pages: requested,
        duration_ms: 12,
        source_sha256: "a".repeat(64),
        options_digest: "0123456789abcdef".into(),
    }
}

/// The page the contract fixtures and the backend tests use.
pub(crate) fn sample_page() -> Page {
    Page {
        page_number: 1,
        warning: None,
        width: 612.0,
        height: 792.0,
        char_count: 47,
        text_coverage_ratio: 0.0123,
        image_coverage_ratio: 0.25,
        requires_ocr: false,
        text_blocks: vec![Block {
            bbox: [72.0, 56.9, 251.7, 76.2],
            text: "Grüße: shipments by region".into(),
            reading_order: 0,
        }],
        tables: vec![Table {
            table_index: 0,
            bbox: [72.0, 100.0, 292.0, 156.0],
            row_count: 2,
            col_count: 2,
            rows: vec![
                vec!["Region".into(), "Orders".into()],
                vec!["North".into(), "48".into()],
            ],
            markdown: "| Region | Orders |\n| --- | --- |\n| North | 48 |".into(),
            detector: Detector::Ruled,
            detector_confidence: 1.0,
        }],
        images: vec![Image {
            bbox: Some([0.0, 400.0, 306.0, 792.0]),
        }],
        whitespace_candidates: 0,
        route: Vec::new(),
    }
}

#[test]
fn warnings_follow_the_python_wording() {
    let pages = vec![sample_page(), Page::failed(2, PAGE_READ_FAILED)];
    let document = ExtractDocument::new(pages, info(5, 2, 500));
    assert_eq!(
        document.warnings,
        vec![
            "Only 2 of 5 pages extracted (limit: 2)".to_string(),
            "Page 2 extraction failed: page_read_failed".to_string(),
        ]
    );
    assert_eq!(document.route, vec![DocumentRoute::PageLimit]);
    assert_eq!(document.engine, ENGINE);
}

#[test]
fn the_route_collects_page_reasons_once() {
    let mut a = sample_page();
    a.route = vec![RouteReason::TableLowConfidence];
    let mut b = sample_page();
    b.page_number = 2;
    b.route = vec![RouteReason::RotatedPage, RouteReason::TableLowConfidence];
    let document = ExtractDocument::new(vec![a, b], info(2, 100, 100));
    assert_eq!(
        document.route,
        vec![
            DocumentRoute::Page(RouteReason::TableLowConfidence),
            DocumentRoute::Page(RouteReason::RotatedPage),
        ]
    );
    let wire: Vec<&str> = document.route.iter().map(|r| r.as_str()).collect();
    assert_eq!(wire, vec!["table_low_confidence", "rotated_page"]);
    // A long document within the requested limit is not routed.
    assert!(ExtractDocument::new(Vec::new(), info(900, 500, 500))
        .route
        .is_empty());
}

#[test]
fn reuse_and_round_trip() {
    let document = ExtractDocument::new(vec![sample_page()], info(1, 100, 100));
    let bytes = document.to_bytes();
    assert_eq!(ExtractDocument::from_bytes(&bytes), Some(document.clone()));
    assert!(document.reusable());
    let mut other = document.clone();
    other.version = 7;
    assert_eq!(ExtractDocument::from_bytes(&other.to_bytes()), None);
    assert_eq!(ExtractDocument::from_bytes(b"{}"), None);
    let cancelled = ExtractDocument::new(vec![Page::failed(1, CANCELLED)], info(1, 100, 100));
    assert!(!cancelled.reusable());
    let routed = ExtractDocument::new(Vec::new(), info(900, 100, 500));
    let back = ExtractDocument::from_bytes(&routed.to_bytes());
    assert_eq!(back.map(|d| d.route), Some(vec![DocumentRoute::PageLimit]));
}

#[test]
fn manifest_has_no_text_and_carries_the_fingerprint() {
    let document = ExtractDocument::new(vec![sample_page()], info(1, 100, 100));
    let bytes = document.to_bytes();
    let manifest = document.manifest("k.json", &bytes, true);
    let rendered = manifest.to_string();
    assert!(!rendered.contains("shipments"));
    assert!(!rendered.contains("Region"));
    assert_eq!(manifest["kind"], "extract");
    assert_eq!(manifest["reused"], true);
    assert_eq!(manifest["totals"]["tables"], 1);
    assert_eq!(manifest["pages"][0]["image_block_count"], 1);
    let section = sample_page().section_text();
    assert_eq!(
        manifest["fingerprint"]["counts"]["chars"],
        section.chars().count()
    );
    assert_eq!(
        manifest["fingerprint"]["hashes"]["text"],
        sequence_hash([section])
    );
}

/// The contract fixtures the backend parses (`backend/tests/test_docproc_extract_r15_05.py`).
/// Regenerate with `DOCPROC_WRITE_FIXTURES=1 cargo test -p docproc-core` after a deliberate
/// change of the layout (and bump `RESULT_VERSION`).
#[test]
fn contract_fixtures_match() {
    let mut low = sample_page();
    low.page_number = 3;
    low.tables.clear();
    low.images.clear();
    low.text_blocks.clear();
    low.char_count = 0;
    low.requires_ocr = true;
    let pages = vec![sample_page(), Page::failed(2, PAGE_READ_FAILED), low];
    let mut document = ExtractDocument::new(pages, info(3, 100, 500));
    document.duration_ms = 31;
    let bytes = document.to_bytes();
    let key = "uploads/0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f/u/doc/docproc/base/pdf-rust.json";
    let manifest =
        serde_json::to_string_pretty(&document.manifest(key, &bytes, false)).unwrap_or_default();
    let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let result_path = dir.join("extract_result_v1.json");
    let manifest_path = dir.join("extract_manifest_v1.json");
    if std::env::var_os("DOCPROC_WRITE_FIXTURES").is_some() {
        let _ = std::fs::write(&result_path, &bytes);
        let _ = std::fs::write(&manifest_path, format!("{manifest}\n"));
    }
    assert_eq!(std::fs::read(&result_path).unwrap_or_default(), bytes);
    assert_eq!(
        std::fs::read_to_string(&manifest_path).unwrap_or_default(),
        format!("{manifest}\n")
    );
}
