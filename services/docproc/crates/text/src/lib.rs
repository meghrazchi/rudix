//! Text stages of rudix-docproc (R15-06), ported from the Python ingestion path so the
//! outputs are identical:
//!
//! - [`normalize`]: `text_normalization.py` (`clean_extracted_sections`).
//! - [`language`]: `language_detection_service.py` (`detect_language_from_text`).
//! - [`dlp`]: `dlp_service.py` (`scan_text_for_dlp` finding counts), with the patterns
//!   generated from the Python definitions (`dlp_patterns.json`).
//! - [`scan`]: the three in one call (`POST /v1/normalize-scan`).
//! - [`tokenizer`]: tiktoken encodings (`tiktoken-rs`, the same BPE ranks).
//! - [`chunk`]: the `token_recursive`, `token_fixed`, `paragraph_recursive`,
//!   `sentence_window`, `page_aware`, and `heading_aware` strategies (`POST /v1/chunk`).
//!
//! Everything is pure: no I/O, no global state besides the lazily compiled patterns and the
//! tokenizer ranks.

pub mod chunk;
pub mod dlp;
pub mod document;
pub mod language;
pub mod normalize;
pub mod pystr;
pub mod result;
pub mod scan;
pub mod tokenizer;

pub use chunk::{chunk_pages, Chunk, ChunkOptionError, ChunkOptions, Strategy};
pub use document::{InputPage, TextInput};
pub use normalize::{clean_sections, CleanedPage, CleaningStats};
pub use result::{ChunkDocument, ChunkInfo, ScanDocument};
pub use scan::{normalize_scan, ScanOptionError, ScanOptions, ScanResult};
