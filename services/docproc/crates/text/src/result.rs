//! The stored results of the text operations (with text) and their manifests (returned over
//! HTTP, without text).
//!
//! The fingerprints are the backend's shadow fingerprints (`chunk_fingerprint` in
//! `stages/chunk.py`, `clean_fingerprint` in `stages/clean_detect.py`), computed with the same
//! `sequence_hash`, so shadow mode compares like with like.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

use crate::chunk::{Chunk, STRATEGY_VERSION};
use crate::language::LanguageResult;
use crate::normalize::{CleanedPage, CleaningStats};
use crate::scan::{DlpCounts, ScanResult};
use docproc_core::ocr::options::hex;
use docproc_core::ocr::quality::python_len;
use docproc_core::ocr::result::sequence_hash;

/// Version of the result and manifest layouts.
pub const RESULT_VERSION: u32 = 1;
/// The engine name recorded with the results.
pub const ENGINE: &str = "docproc";

fn result_fields(kind: &str, result_key: &str, bytes: &[u8], reused: bool) -> Value {
    json!({
        "version": RESULT_VERSION,
        "kind": kind,
        "engine": ENGINE,
        "result_key": result_key,
        "result_sha256": hex(&Sha256::digest(bytes)),
        "result_bytes": bytes.len(),
        "reused": reused,
    })
}

fn merge(mut base: Value, extra: Value) -> Value {
    if let (Some(base), Value::Object(extra)) = (base.as_object_mut(), extra) {
        base.extend(extra);
    }
    base
}

/// The `/v1/normalize-scan` result.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScanDocument {
    /// [`RESULT_VERSION`].
    pub version: u32,
    /// [`ENGINE`].
    pub engine: String,
    /// Wall time, milliseconds.
    pub duration_ms: u64,
    /// Cleaned pages, in input order.
    pub pages: Vec<CleanedPage>,
    /// Summed cleaning statistics.
    pub stats: CleaningStats,
    /// The detected language, when asked for.
    pub language: Option<LanguageResult>,
    /// DLP counts, when asked for.
    pub dlp: Option<DlpCounts>,
    /// SHA-256 of the staged input.
    pub source_sha256: String,
    /// Options digest.
    pub options_digest: String,
}

/// `f"{value:.3f}"`.
fn fixed3(value: f64) -> String {
    format!("{value:.3}")
}

impl ScanDocument {
    /// The document of a scan.
    pub fn new(
        scan: ScanResult,
        duration_ms: u64,
        source_sha256: String,
        options_digest: String,
    ) -> ScanDocument {
        ScanDocument {
            version: RESULT_VERSION,
            engine: ENGINE.to_string(),
            duration_ms,
            pages: scan.pages,
            stats: scan.stats,
            language: scan.language,
            dlp: scan.dlp,
            source_sha256,
            options_digest,
        }
    }

    /// Serialized result bytes (compact JSON).
    pub fn to_bytes(&self) -> Vec<u8> {
        serde_json::to_vec(self).unwrap_or_default()
    }

    /// Parses stored bytes; `None` when they are not a result of this version.
    pub fn from_bytes(bytes: &[u8]) -> Option<ScanDocument> {
        serde_json::from_slice::<ScanDocument>(bytes)
            .ok()
            .filter(|document| document.version == RESULT_VERSION)
    }

    /// The shadow fingerprint (`clean_fingerprint`).
    pub fn fingerprint(&self) -> Value {
        let chars: usize = self.pages.iter().map(|p| python_len(&p.text)).sum();
        let (code, confidence) = self.language.as_ref().map_or((String::new(), 0.0), |l| {
            (l.code.clone().unwrap_or_default(), l.confidence)
        });
        let findings = self
            .dlp
            .as_ref()
            .map(|d| d.findings.as_slice())
            .unwrap_or(&[]);
        let total: u64 = findings.iter().map(|f| f.count).sum();
        json!({
            "counts": {"pages": self.pages.len(), "chars": chars, "dlp_findings": total},
            "hashes": {
                "page_numbers": sequence_hash(self.pages.iter().map(|p| p.page_number.to_string())),
                "text": sequence_hash(self.pages.iter().map(|p| p.text.clone())),
                "stats": sequence_hash(self.stats.values().iter().map(u64::to_string)),
                "language": sequence_hash([code, fixed3(confidence)]),
                "dlp": sequence_hash(findings.iter().map(|f| format!("{}:{}", f.category, f.count))),
            },
        })
    }

    /// The manifest: statistics, language, DLP counts, no text.
    pub fn manifest(&self, result_key: &str, bytes: &[u8], reused: bool) -> Value {
        merge(
            result_fields("normalize-scan", result_key, bytes, reused),
            json!({
                "duration_ms": self.duration_ms,
                "page_count": self.pages.len(),
                "stats": self.stats,
                "language": self.language,
                "dlp": self.dlp,
                "fingerprint": self.fingerprint(),
            }),
        )
    }
}

/// The `/v1/chunk` result.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChunkDocument {
    /// [`RESULT_VERSION`].
    pub version: u32,
    /// [`ENGINE`].
    pub engine: String,
    /// Wall time, milliseconds.
    pub duration_ms: u64,
    /// The strategy name.
    pub strategy: String,
    /// The strategy version (`1.0` for every ported strategy).
    pub strategy_version: String,
    /// The encoding name.
    pub encoding: String,
    /// The chunks, in order.
    pub chunks: Vec<Chunk>,
    /// SHA-256 of the staged input.
    pub source_sha256: String,
    /// Options digest.
    pub options_digest: String,
}

/// The inputs of [`ChunkDocument::new`] besides the chunks.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ChunkInfo {
    /// The strategy name.
    pub strategy: String,
    /// The encoding name.
    pub encoding: String,
    /// Wall time, milliseconds.
    pub duration_ms: u64,
    /// SHA-256 of the staged input.
    pub source_sha256: String,
    /// Options digest.
    pub options_digest: String,
}

impl ChunkDocument {
    /// The document of a chunking run.
    pub fn new(chunks: Vec<Chunk>, info: ChunkInfo) -> ChunkDocument {
        ChunkDocument {
            version: RESULT_VERSION,
            engine: ENGINE.to_string(),
            duration_ms: info.duration_ms,
            strategy: info.strategy,
            strategy_version: STRATEGY_VERSION.to_string(),
            encoding: info.encoding,
            chunks,
            source_sha256: info.source_sha256,
            options_digest: info.options_digest,
        }
    }

    /// Serialized result bytes (compact JSON).
    pub fn to_bytes(&self) -> Vec<u8> {
        serde_json::to_vec(self).unwrap_or_default()
    }

    /// Parses stored bytes; `None` when they are not a result of this version.
    pub fn from_bytes(bytes: &[u8]) -> Option<ChunkDocument> {
        serde_json::from_slice::<ChunkDocument>(bytes)
            .ok()
            .filter(|document| document.version == RESULT_VERSION)
    }

    /// The shadow fingerprint (`chunk_fingerprint`).
    pub fn fingerprint(&self) -> Value {
        let tokens: u64 = self.chunks.iter().map(|c| c.token_count).sum();
        json!({
            "counts": {"chunks": self.chunks.len(), "tokens": tokens},
            "hashes": {
                "text": sequence_hash(self.chunks.iter().map(|c| c.text.clone())),
                "token_counts": sequence_hash(self.chunks.iter().map(|c| c.token_count.to_string())),
                "page_numbers": sequence_hash(
                    self.chunks
                        .iter()
                        .map(|c| c.page_number.map(|p| p.to_string()).unwrap_or_default()),
                ),
            },
        })
    }

    /// The manifest: counts and the fingerprint, no text.
    pub fn manifest(&self, result_key: &str, bytes: &[u8], reused: bool) -> Value {
        merge(
            result_fields("chunk", result_key, bytes, reused),
            json!({
                "duration_ms": self.duration_ms,
                "strategy": self.strategy,
                "strategy_version": self.strategy_version,
                "encoding": self.encoding,
                "chunk_count": self.chunks.len(),
                "fingerprint": self.fingerprint(),
            }),
        )
    }
}

#[cfg(test)]
#[path = "result_tests.rs"]
mod tests;
