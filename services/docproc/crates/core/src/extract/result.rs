//! The extraction result (written to object storage, with text) and the manifest (returned
//! over HTTP, without text).
//!
//! The backend rebuilds the Python `ExtractionResult` from the result
//! (`backend/app/workers/ingestion/docproc_extract.py`) and classifies the document with
//! `pdf_classifier.py` from the page inputs. The manifest's fingerprint is the extract
//! stage's shadow fingerprint (`_PageSink.fingerprint` in `stages/extract.py`): page,
//! character, and table counts, and `sequence_hash` of page numbers and page section texts.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

use super::page::{Page, RouteReason};
use crate::ocr::options::hex;
use crate::ocr::quality::python_len;
use crate::ocr::result::sequence_hash;

/// Version of the result and manifest layout.
pub const RESULT_VERSION: u32 = 1;
/// The engine name recorded on the document and its tables.
pub const ENGINE: &str = "docproc";
/// Warning code of a page the PDF library could not read.
pub const PAGE_READ_FAILED: &str = "page_read_failed";
/// Warning code of a page whose analysis failed (a caught panic).
pub const ANALYSIS_FAILED: &str = "analysis_failed";
/// Warning code of a page not extracted because the request stopped waiting.
pub const CANCELLED: &str = "cancelled";

/// Why the whole document routes to the Python path (on top of the page reasons).
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DocumentRoute {
    /// The document has more pages than the service limit lets it extract, and fewer
    /// than the backend asked for: the Python path would extract more.
    PageLimit,
    /// A page reason.
    #[serde(untagged)]
    Page(RouteReason),
}

impl DocumentRoute {
    /// The wire value.
    pub fn as_str(self) -> &'static str {
        match self {
            DocumentRoute::Page(reason) => reason.as_str(),
            DocumentRoute::PageLimit => "page_limit",
        }
    }
}

/// The whole result, as stored at `options.result_key`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExtractDocument {
    /// [`RESULT_VERSION`].
    pub version: u32,
    /// [`ENGINE`].
    pub engine: String,
    /// Pages in the document.
    pub page_count: u32,
    /// The effective page limit.
    pub max_pages: u32,
    /// Wall time, milliseconds.
    pub duration_ms: u64,
    /// Document warnings, in the Python wording.
    pub warnings: Vec<String>,
    /// Reasons to extract this document with the Python path instead (empty: use this).
    pub route: Vec<DocumentRoute>,
    /// The extracted pages, in order.
    pub pages: Vec<Page>,
    /// SHA-256 of the source object.
    pub source_sha256: String,
    /// `ExtractOptions::digest` of the request.
    pub options_digest: String,
}

/// The inputs of [`ExtractDocument::new`] besides the pages.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DocumentInfo {
    /// Pages in the document.
    pub page_count: u32,
    /// The effective page limit.
    pub max_pages: u32,
    /// The limit the backend asked for.
    pub requested_max_pages: u32,
    /// Wall time, milliseconds.
    pub duration_ms: u64,
    /// SHA-256 of the source.
    pub source_sha256: String,
    /// Options digest.
    pub options_digest: String,
}

impl ExtractDocument {
    /// Builds the document: warnings (Python wording) and the route.
    pub fn new(pages: Vec<Page>, info: DocumentInfo) -> ExtractDocument {
        let mut warnings = Vec::new();
        let processed = u32::try_from(pages.len()).unwrap_or(u32::MAX);
        if processed < info.page_count {
            warnings.push(format!(
                "Only {processed} of {} pages extracted (limit: {})",
                info.page_count, info.max_pages
            ));
        }
        for page in &pages {
            if let Some(code) = &page.warning {
                warnings.push(format!(
                    "Page {} extraction failed: {code}",
                    page.page_number
                ));
            }
        }
        let mut route: Vec<DocumentRoute> = pages
            .iter()
            .flat_map(|p| p.route.iter().copied().map(DocumentRoute::Page))
            .collect();
        if info.page_count > info.max_pages && info.max_pages < info.requested_max_pages {
            route.push(DocumentRoute::PageLimit);
        }
        route.sort();
        route.dedup();
        ExtractDocument {
            version: RESULT_VERSION,
            engine: ENGINE.to_string(),
            page_count: info.page_count,
            max_pages: info.max_pages,
            duration_ms: info.duration_ms,
            warnings,
            route,
            pages,
            source_sha256: info.source_sha256,
            options_digest: info.options_digest,
        }
    }

    /// Whether a stored copy may answer a retry: no page was cut short by cancellation.
    pub fn reusable(&self) -> bool {
        !self
            .pages
            .iter()
            .any(|p| p.warning.as_deref() == Some(CANCELLED))
    }

    /// Serialized result bytes (compact JSON).
    pub fn to_bytes(&self) -> Vec<u8> {
        serde_json::to_vec(self).unwrap_or_default()
    }

    /// Parses stored bytes; `None` when they are not a result of this version.
    pub fn from_bytes(bytes: &[u8]) -> Option<ExtractDocument> {
        serde_json::from_slice::<ExtractDocument>(bytes)
            .ok()
            .filter(|document| document.version == RESULT_VERSION)
    }

    /// The shadow-mode fingerprint (`_PageSink.fingerprint`).
    pub fn fingerprint(&self) -> Value {
        let sections: Vec<String> = self.pages.iter().map(Page::section_text).collect();
        let chars: usize = sections.iter().map(|s| python_len(s)).sum();
        let tables: usize = self.pages.iter().map(|p| p.tables.len()).sum();
        json!({
            "counts": {"pages": self.pages.len(), "chars": chars, "tables": tables},
            "hashes": {
                "page_numbers": sequence_hash(self.pages.iter().map(|p| p.page_number.to_string())),
                "text": sequence_hash(sections),
            },
        })
    }

    /// The manifest returned over HTTP: page statistics, no text.
    pub fn manifest(&self, result_key: &str, result_bytes: &[u8], reused: bool) -> Value {
        let pages: Vec<Value> = self
            .pages
            .iter()
            .map(|p| {
                json!({
                    "page_number": p.page_number,
                    "warning": p.warning,
                    "char_count": p.char_count,
                    "text_coverage_ratio": p.text_coverage_ratio,
                    "image_coverage_ratio": p.image_coverage_ratio,
                    "requires_ocr": p.requires_ocr,
                    "text_block_count": p.text_blocks.len(),
                    "table_block_count": p.tables.len(),
                    "image_block_count": p.images.len(),
                })
            })
            .collect();
        let sum = |f: fn(&Page) -> usize| self.pages.iter().map(f).sum::<usize>();
        json!({
            "version": self.version,
            "kind": "extract",
            "engine": self.engine,
            "result_key": result_key,
            "result_sha256": hex(&Sha256::digest(result_bytes)),
            "result_bytes": result_bytes.len(),
            "reused": reused,
            "page_count": self.page_count,
            "max_pages": self.max_pages,
            "duration_ms": self.duration_ms,
            "route": self.route.iter().map(|r| r.as_str()).collect::<Vec<_>>(),
            "totals": {
                "text_blocks": sum(|p| p.text_blocks.len()),
                "tables": sum(|p| p.tables.len()),
                "images": sum(|p| p.images.len()),
                "whitespace_candidates": sum(|p| p.whitespace_candidates),
            },
            "pages": pages,
            "fingerprint": self.fingerprint(),
        })
    }
}

#[cfg(test)]
#[path = "result_tests.rs"]
mod tests;
