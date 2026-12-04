//! The OCR result (written to object storage, with page text) and the manifest (returned
//! over HTTP, without text).
//!
//! The result mirrors the Python `OcrDocumentResult` (`ocr_service.py`): per page the page
//! number, status, text, and the character-density confidence, plus what the Python engine
//! cannot report: Tesseract's own word confidence and the page duration. The manifest
//! carries the shadow-mode fingerprint, computed exactly like `ocr_fingerprint` in
//! `backend/app/workers/ingestion/stages/ocr.py`.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

use super::options::hex;
use super::quality::{
    char_density_confidence, python_len, python_strip, round3, rounded_mean, tesseract_confidence,
};

/// Version of the result and manifest layout.
pub const RESULT_VERSION: u32 = 1;

/// Status of one page.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PageStatus {
    /// Tesseract produced text (possibly empty).
    Completed,
    /// The page could not be rasterized or recognized; see the warning.
    Failed,
}

impl PageStatus {
    /// The wire value, as the Python path names it.
    pub fn as_str(self) -> &'static str {
        match self {
            PageStatus::Completed => "completed",
            PageStatus::Failed => "failed",
        }
    }
}

/// Why a page failed. A fixed code: never an exception text, a path, or document content.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PageWarning {
    /// The PDF could not be opened (corrupt, encrypted, not a PDF).
    PdfOpenFailed,
    /// The page number is beyond the document's last page.
    PageOutOfRange,
    /// The rasterized page would exceed `DOCPROC_MAX_PAGE_PIXELS`.
    PageTooLarge,
    /// PDFium failed to render the page.
    RenderFailed,
    /// Tesseract failed on the page.
    RecognizeFailed,
    /// Rendering and recognition took longer than the per-page budget.
    PageTimeout,
    /// The job was cancelled (request timeout) before the page ran.
    Cancelled,
}

impl PageWarning {
    /// The wire value.
    pub fn as_str(self) -> &'static str {
        match self {
            PageWarning::PdfOpenFailed => "pdf_open_failed",
            PageWarning::PageOutOfRange => "page_out_of_range",
            PageWarning::PageTooLarge => "page_too_large",
            PageWarning::RenderFailed => "render_failed",
            PageWarning::RecognizeFailed => "recognize_failed",
            PageWarning::PageTimeout => "page_timeout",
            PageWarning::Cancelled => "cancelled",
        }
    }

    /// Whether the failure may not recur on a new attempt (a timeout, a recognizer failure
    /// or panic, a cancelled job). A stored result with such a page is not reused.
    pub fn is_transient(self) -> bool {
        matches!(
            self,
            PageWarning::RecognizeFailed | PageWarning::PageTimeout | PageWarning::Cancelled
        )
    }
}

/// Status of the document, by the Python rules.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DocumentStatus {
    /// Every page completed.
    Completed,
    /// Some pages failed, some completed.
    Partial,
    /// No page completed and at least one failed.
    Failed,
    /// No candidate page.
    Skipped,
}

/// One OCR'd page, text included.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OcrPage {
    /// 1-based page number, as requested.
    pub page_number: u32,
    /// Page status.
    pub status: PageStatus,
    /// Why the page failed.
    pub warning: Option<PageWarning>,
    /// Character-density confidence, rounded to three places (the Python value).
    pub confidence: f64,
    /// Tesseract's mean word confidence, 0 to 1, rounded; `None` without text.
    pub tesseract_confidence: Option<f64>,
    /// Characters of the stripped text (Python `len`).
    pub char_count: u64,
    /// Rendering plus recognition time, milliseconds.
    pub duration_ms: u64,
    /// The stripped page text (empty for a failed page).
    pub text: String,
}

impl OcrPage {
    /// A completed page from Tesseract's raw output and mean word confidence.
    pub fn completed(page_number: u32, raw_text: &str, mean_conf: i32, duration_ms: u64) -> Self {
        let text = mupdf_lines(raw_text);
        OcrPage {
            page_number,
            status: PageStatus::Completed,
            warning: None,
            confidence: round3(char_density_confidence(&text)),
            tesseract_confidence: tesseract_confidence(mean_conf, &text),
            char_count: python_len(&text) as u64,
            duration_ms,
            text,
        }
    }

    /// A failed page: no text, confidence 0 (as Python records it).
    pub fn failed(page_number: u32, warning: PageWarning, duration_ms: u64) -> Self {
        OcrPage {
            page_number,
            status: PageStatus::Failed,
            warning: Some(warning),
            confidence: 0.0,
            tesseract_confidence: None,
            char_count: 0,
            duration_ms,
            text: String::new(),
        }
    }
}

/// Tesseract's text laid out as the Python path receives it from MuPDF: one line per text
/// line, no blank lines between paragraphs (Tesseract separates them with an empty line),
/// then stripped like Python's `str.strip()`.
pub fn mupdf_lines(raw_text: &str) -> String {
    let lines: Vec<&str> = raw_text
        .split('\n')
        .filter(|line| !python_strip(line).is_empty())
        .collect();
    python_strip(&lines.join("\n")).to_string()
}

/// The whole result, as stored at `options.result_key`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OcrDocument {
    /// [`RESULT_VERSION`].
    pub version: u32,
    /// Document status.
    pub status: DocumentStatus,
    /// Tesseract language codes used.
    pub languages: Vec<String>,
    /// Rasterization resolution.
    pub dpi: u32,
    /// Wall time of the job, milliseconds.
    pub duration_ms: u64,
    /// Mean character-density confidence of the completed pages (Python `avg_confidence`);
    /// 0 when the PDF could not be opened, as the Python path records it.
    pub avg_confidence: Option<f64>,
    /// Mean Tesseract confidence of the completed pages that have text.
    pub avg_tesseract_confidence: Option<f64>,
    /// Pages in request order.
    pub pages: Vec<OcrPage>,
    /// SHA-256 of the source object, so a stored result is reused only for the same bytes.
    pub source_sha256: String,
    /// `OcrOptions::digest` of the request that produced it.
    pub options_digest: String,
}

/// The Python status rule: `failed` when nothing completed and something failed, `partial`
/// when something failed, `skipped` without pages, else `completed`.
pub fn document_status(pages: &[OcrPage]) -> DocumentStatus {
    if pages.is_empty() {
        return DocumentStatus::Skipped;
    }
    let completed = pages
        .iter()
        .filter(|p| p.status == PageStatus::Completed)
        .count();
    let failed = pages.len() - completed;
    match (completed, failed) {
        (0, _) => DocumentStatus::Failed,
        (_, 0) => DocumentStatus::Completed,
        _ => DocumentStatus::Partial,
    }
}

impl OcrDocument {
    /// Builds the document from its pages and computes status and averages.
    pub fn new(
        pages: Vec<OcrPage>,
        languages: Vec<String>,
        dpi: u32,
        duration_ms: u64,
        source_sha256: String,
        options_digest: String,
    ) -> Self {
        let completed: Vec<&OcrPage> = pages
            .iter()
            .filter(|p| p.status == PageStatus::Completed)
            .collect();
        let density: Vec<f64> = completed.iter().map(|p| p.confidence).collect();
        let tesseract: Vec<f64> = completed
            .iter()
            .filter_map(|p| p.tesseract_confidence)
            .collect();
        let open_failed = !pages.is_empty()
            && pages
                .iter()
                .all(|p| p.warning == Some(PageWarning::PdfOpenFailed));
        let avg_confidence = if open_failed {
            Some(0.0)
        } else {
            rounded_mean(&density)
        };
        OcrDocument {
            version: RESULT_VERSION,
            status: document_status(&pages),
            languages,
            dpi,
            duration_ms: if pages.is_empty() { 0 } else { duration_ms },
            avg_confidence,
            avg_tesseract_confidence: rounded_mean(&tesseract),
            pages,
            source_sha256,
            options_digest,
        }
    }

    /// Whether a stored copy may answer a retry: no page failed for a transient reason, and
    /// none was refused as too large (`DOCPROC_MAX_PAGE_PIXELS` is an operator limit outside
    /// the options digest, so a raised limit must take effect on the next attempt).
    pub fn reusable(&self) -> bool {
        !self.pages.iter().any(|p| {
            p.warning
                .is_some_and(|w| w.is_transient() || w == PageWarning::PageTooLarge)
        })
    }

    /// Serialized result bytes (compact JSON).
    pub fn to_bytes(&self) -> Vec<u8> {
        serde_json::to_vec(self).unwrap_or_default()
    }

    /// Parses stored result bytes; `None` when they are not a result of this version.
    pub fn from_bytes(bytes: &[u8]) -> Option<OcrDocument> {
        serde_json::from_slice::<OcrDocument>(bytes)
            .ok()
            .filter(|document| document.version == RESULT_VERSION)
    }

    /// The shadow-mode fingerprint (`ocr_fingerprint` in the backend).
    pub fn fingerprint(&self) -> Value {
        let completed = self
            .pages
            .iter()
            .filter(|p| p.status == PageStatus::Completed)
            .count();
        json!({
            "counts": {
                "pages": self.pages.len(),
                "pages_completed": completed,
                "pages_failed": self.pages.len() - completed,
            },
            "hashes": {
                "page_numbers": sequence_hash(self.pages.iter().map(|p| p.page_number.to_string())),
                "statuses": sequence_hash(self.pages.iter().map(|p| p.status.as_str().to_string())),
                "text": sequence_hash(self.pages.iter().map(|p| p.text.clone())),
            },
        })
    }

    /// The manifest returned over HTTP: everything but page text, plus where the result is.
    pub fn manifest(&self, result_key: &str, result_bytes: &[u8], reused: bool) -> Value {
        let pages: Vec<Value> = self
            .pages
            .iter()
            .map(|page| {
                json!({
                    "page_number": page.page_number,
                    "status": page.status,
                    "warning": page.warning,
                    "confidence": page.confidence,
                    "tesseract_confidence": page.tesseract_confidence,
                    "char_count": page.char_count,
                    "duration_ms": page.duration_ms,
                })
            })
            .collect();
        json!({
            "version": self.version,
            "kind": "ocr",
            "result_key": result_key,
            "result_sha256": hex(&Sha256::digest(result_bytes)),
            "result_bytes": result_bytes.len(),
            "reused": reused,
            "status": self.status,
            "languages": self.languages,
            "dpi": self.dpi,
            "duration_ms": self.duration_ms,
            "avg_confidence": self.avg_confidence,
            "avg_tesseract_confidence": self.avg_tesseract_confidence,
            "pages": pages,
            "fingerprint": self.fingerprint(),
        })
    }
}

/// `sequence_hash` of `backend/app/workers/ingestion/engines.py`: SHA-256 over each value's
/// UTF-8 length (8 bytes, big endian) and bytes; the first 16 hex characters.
pub fn sequence_hash<I: IntoIterator<Item = String>>(values: I) -> String {
    let mut digest = Sha256::new();
    for value in values {
        let raw = value.as_bytes();
        digest.update((raw.len() as u64).to_be_bytes());
        digest.update(raw);
    }
    hex(&digest.finalize())[..16].to_string()
}

#[cfg(test)]
#[path = "result_tests.rs"]
mod tests;
