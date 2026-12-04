use super::*;

fn doc(pages: Vec<OcrPage>) -> OcrDocument {
    OcrDocument::new(
        pages,
        vec!["eng".into()],
        300,
        42,
        "abc".into(),
        "digest".into(),
    )
}

#[test]
fn sequence_hash_matches_the_python_values() {
    // Computed with backend/app/workers/ingestion/engines.py::sequence_hash.
    assert_eq!(
        sequence_hash(["1".to_string(), "2".to_string()]),
        "c502b17784e13034"
    );
    assert_eq!(
        sequence_hash(["completed".to_string(), "failed".to_string()]),
        "c309ae9df7aab4c5"
    );
    assert_eq!(
        sequence_hash(["Grüße".to_string(), String::new()]),
        "2fb095161d09b34b"
    );
    assert_eq!(sequence_hash(Vec::<String>::new()), "e3b0c44298fc1c14");
}

#[test]
fn completed_page_strips_and_scores_like_python() {
    let page = OcrPage::completed(2, "\n  Hello world  \n\u{c}", 88, 7);
    assert_eq!(page.text, "Hello world");
    assert_eq!(page.char_count, 11);
    assert_eq!(page.confidence, 0.147);
    assert_eq!(page.tesseract_confidence, Some(0.88));
    assert_eq!(page.status, PageStatus::Completed);
    assert_eq!(page.warning, None);
    let empty = OcrPage::completed(3, " \n", 0, 1);
    assert_eq!(empty.confidence, 0.0);
    assert_eq!(empty.tesseract_confidence, None);
}

#[test]
fn paragraph_blank_lines_are_dropped_like_mupdf() {
    assert_eq!(
        mupdf_lines("Title\n\nFirst line\nsecond line\n \n\nLast\n"),
        "Title\nFirst line\nsecond line\nLast"
    );
    assert_eq!(mupdf_lines("\n \n"), "");
    let page = OcrPage::completed(1, "a\n\nb", 90, 1);
    assert_eq!(page.text, "a\nb");
    assert_eq!(page.char_count, 3);
}

#[test]
fn status_rules_follow_python() {
    let ok = OcrPage::completed(1, &"a".repeat(120), 90, 1);
    let bad = OcrPage::failed(2, PageWarning::RenderFailed, 1);
    assert_eq!(document_status(&[]), DocumentStatus::Skipped);
    assert_eq!(
        document_status(std::slice::from_ref(&ok)),
        DocumentStatus::Completed
    );
    assert_eq!(
        document_status(&[ok.clone(), bad.clone()]),
        DocumentStatus::Partial
    );
    assert_eq!(
        document_status(std::slice::from_ref(&bad)),
        DocumentStatus::Failed
    );
    let partial = doc(vec![ok, bad]);
    assert_eq!(partial.avg_confidence, Some(0.82));
    assert_eq!(partial.avg_tesseract_confidence, Some(0.9));
    assert_eq!(partial.duration_ms, 42);
    let skipped = doc(vec![]);
    assert_eq!(skipped.status, DocumentStatus::Skipped);
    assert_eq!(skipped.duration_ms, 0);
    assert_eq!(skipped.avg_confidence, None);
}

#[test]
fn an_unopenable_pdf_averages_zero_like_python() {
    // `run_ocr`'s open-failure branch returns `avg_confidence=0.0`, not `None`.
    let failed = doc(vec![
        OcrPage::failed(1, PageWarning::PdfOpenFailed, 0),
        OcrPage::failed(2, PageWarning::PdfOpenFailed, 0),
    ]);
    assert_eq!(failed.status, DocumentStatus::Failed);
    assert_eq!(failed.avg_confidence, Some(0.0));
    assert_eq!(failed.avg_tesseract_confidence, None);
    // Pages that failed for other reasons keep the Python `None`.
    let render = doc(vec![OcrPage::failed(1, PageWarning::RenderFailed, 0)]);
    assert_eq!(render.avg_confidence, None);
}

#[test]
fn only_results_without_transient_or_limit_failures_are_reusable() {
    let ok = OcrPage::completed(1, "text", 50, 3);
    assert!(doc(vec![ok.clone()]).reusable());
    assert!(doc(vec![]).reusable());
    for (warning, transient) in [
        (PageWarning::PdfOpenFailed, false),
        (PageWarning::PageOutOfRange, false),
        (PageWarning::PageTooLarge, false),
        (PageWarning::RenderFailed, false),
        (PageWarning::RecognizeFailed, true),
        (PageWarning::PageTimeout, true),
        (PageWarning::Cancelled, true),
    ] {
        assert_eq!(warning.is_transient(), transient, "{warning:?}");
        let document = doc(vec![ok.clone(), OcrPage::failed(2, warning, 1)]);
        let reusable = !transient && warning != PageWarning::PageTooLarge;
        assert_eq!(document.reusable(), reusable, "{warning:?}");
    }
}

#[test]
fn round_trips_and_refuses_other_versions() {
    let document = doc(vec![OcrPage::completed(1, "text", 50, 3)]);
    let bytes = document.to_bytes();
    assert_eq!(OcrDocument::from_bytes(&bytes), Some(document.clone()));
    let mut other = document.clone();
    other.version = 99;
    assert_eq!(OcrDocument::from_bytes(&other.to_bytes()), None);
    assert_eq!(OcrDocument::from_bytes(b"not json"), None);
}

#[test]
fn manifest_has_no_text_and_carries_the_fingerprint() {
    let document = doc(vec![
        OcrPage::completed(1, "secret page text", 70, 3),
        OcrPage::failed(4, PageWarning::PageOutOfRange, 0),
    ]);
    let bytes = document.to_bytes();
    let manifest = document.manifest("k.json", &bytes, true);
    let rendered = manifest.to_string();
    assert!(!rendered.contains("secret page text"));
    assert_eq!(manifest["kind"], "ocr");
    assert_eq!(manifest["reused"], true);
    assert_eq!(manifest["status"], "partial");
    assert_eq!(manifest["result_bytes"], bytes.len());
    assert_eq!(manifest["result_sha256"].as_str().map(str::len), Some(64));
    assert_eq!(manifest["pages"][1]["warning"], "page_out_of_range");
    assert_eq!(manifest["fingerprint"]["counts"]["pages_failed"], 1);
    assert_eq!(
        manifest["fingerprint"]["hashes"]["statuses"],
        sequence_hash(["completed".to_string(), "failed".to_string()])
    );
    assert_eq!(
        manifest["fingerprint"]["hashes"]["text"],
        sequence_hash(["secret page text".to_string(), String::new()])
    );
}

#[test]
fn wire_values_are_stable() {
    for (warning, value) in [
        (PageWarning::PdfOpenFailed, "pdf_open_failed"),
        (PageWarning::PageOutOfRange, "page_out_of_range"),
        (PageWarning::PageTooLarge, "page_too_large"),
        (PageWarning::RenderFailed, "render_failed"),
        (PageWarning::RecognizeFailed, "recognize_failed"),
        (PageWarning::PageTimeout, "page_timeout"),
        (PageWarning::Cancelled, "cancelled"),
    ] {
        assert_eq!(warning.as_str(), value);
        assert_eq!(
            serde_json::to_value(warning).unwrap_or_default(),
            serde_json::json!(value)
        );
    }
    assert_eq!(PageStatus::Failed.as_str(), "failed");
}

/// The contract fixtures the backend parses (`backend/tests/test_docproc_ocr_r15_04.py`).
/// Regenerate with `DOCPROC_WRITE_FIXTURES=1 cargo test -p docproc-core` after a deliberate
/// change of the result layout (and bump `RESULT_VERSION`).
#[test]
fn contract_fixtures_match() {
    let document = OcrDocument::new(
        vec![
            OcrPage::completed(2, "\n Grüße aus dem Lager.\nZweite Zeile  \n", 91, 412),
            OcrPage::failed(5, PageWarning::PageOutOfRange, 0),
            OcrPage::completed(1, "", 0, 37),
        ],
        vec!["deu".into(), "eng".into()],
        300,
        455,
        "a".repeat(64),
        "0123456789abcdef".into(),
    );
    let bytes = document.to_bytes();
    let key = "uploads/0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f/u/doc/docproc/base/ocr-rust.json";
    let manifest =
        serde_json::to_string_pretty(&document.manifest(key, &bytes, false)).unwrap_or_default();
    let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    if std::env::var_os("DOCPROC_WRITE_FIXTURES").is_some() {
        let _ = std::fs::write(dir.join("ocr_result_v1.json"), &bytes);
        let _ = std::fs::write(dir.join("ocr_manifest_v1.json"), format!("{manifest}\n"));
    }
    let stored = std::fs::read(dir.join("ocr_result_v1.json")).unwrap_or_default();
    let stored_manifest =
        std::fs::read_to_string(dir.join("ocr_manifest_v1.json")).unwrap_or_default();
    assert_eq!(stored, bytes);
    assert_eq!(stored_manifest, format!("{manifest}\n"));
}
