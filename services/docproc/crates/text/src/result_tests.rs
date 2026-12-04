use super::*;
use crate::dlp::Finding;

fn scan_document() -> ScanDocument {
    ScanDocument::new(
        ScanResult {
            pages: vec![
                CleanedPage {
                    page_number: 1,
                    text: "héllo".to_string(),
                    char_count: 5,
                },
                CleanedPage {
                    page_number: 2,
                    text: String::new(),
                    char_count: 0,
                },
            ],
            stats: CleaningStats {
                pages_total: 2,
                ..CleaningStats::default()
            },
            language: Some(LanguageResult {
                code: Some("fr".to_string()),
                confidence: 0.25,
            }),
            dlp: Some(DlpCounts {
                findings: vec![Finding {
                    category: "ssn".to_string(),
                    count: 2,
                }],
                total_findings: 2,
                skipped: false,
            }),
        },
        7,
        "source".to_string(),
        "digest".to_string(),
    )
}

#[test]
fn scan_documents_round_trip_and_fingerprint_like_python() {
    let document = scan_document();
    let bytes = document.to_bytes();
    assert_eq!(ScanDocument::from_bytes(&bytes), Some(document.clone()));
    assert_eq!(ScanDocument::from_bytes(b"{}"), None);
    let fingerprint = document.fingerprint();
    assert_eq!(fingerprint["counts"]["chars"], 5);
    assert_eq!(fingerprint["counts"]["dlp_findings"], 2);
    // Python: sequence_hash(["fr", f"{0.25:.3f}"]) and sequence_hash(["ssn:2"]).
    assert_eq!(
        fingerprint["hashes"]["language"],
        sequence_hash(["fr".to_string(), "0.250".to_string()])
    );
    assert_eq!(
        fingerprint["hashes"]["dlp"],
        sequence_hash(["ssn:2".to_string()])
    );
    let manifest = document.manifest("k.json", &bytes, true);
    assert_eq!(manifest["kind"], "normalize-scan");
    assert_eq!(manifest["reused"], true);
    assert_eq!(manifest["result_bytes"], bytes.len());
    assert_eq!(manifest["page_count"], 2);
    assert!(!manifest.to_string().contains("héllo"));
}

#[test]
fn a_scan_without_language_or_dlp_fingerprints_empty_values() {
    let mut document = scan_document();
    document.language = None;
    document.dlp = None;
    let fingerprint = document.fingerprint();
    assert_eq!(
        fingerprint["hashes"]["language"],
        sequence_hash([String::new(), "0.000".to_string()])
    );
    assert_eq!(fingerprint["counts"]["dlp_findings"], 0);
}

#[test]
fn chunk_documents_round_trip_and_fingerprint_like_python() {
    let chunk = |index: u64, page: Option<i64>, text: &str| Chunk {
        chunk_index: index,
        page_number: page,
        text: text.to_string(),
        token_count: 3,
        section_path: None,
        block_type: None,
    };
    let document = ChunkDocument::new(
        vec![chunk(0, Some(4), "secret text"), chunk(1, None, "more")],
        ChunkInfo {
            strategy: "token_recursive".to_string(),
            encoding: "cl100k_base".to_string(),
            duration_ms: 1,
            source_sha256: "s".to_string(),
            options_digest: "d".to_string(),
        },
    );
    let bytes = document.to_bytes();
    assert_eq!(ChunkDocument::from_bytes(&bytes), Some(document.clone()));
    assert_eq!(ChunkDocument::from_bytes(b"[]"), None);
    let fingerprint = document.fingerprint();
    assert_eq!(fingerprint["counts"]["tokens"], 6);
    assert_eq!(
        fingerprint["hashes"]["page_numbers"],
        sequence_hash(["4".to_string(), String::new()])
    );
    let manifest = document.manifest("k.json", &bytes, false);
    assert_eq!(manifest["kind"], "chunk");
    assert_eq!(manifest["chunk_count"], 2);
    assert_eq!(manifest["strategy_version"], "1.0");
    assert!(!manifest.to_string().contains("secret text"));
}
