//! `POST /v1/chunk`: the chunking strategies of
//! `backend/app/domains/documents/chunking/strategies/`, ported line for line so chunk
//! boundaries, token counts, texts (and so `chunk_hash`, which the worker computes from the
//! text with the Python function) are identical.
//!
//! `hierarchical` and `adaptive_hybrid` compose these and stay on the Python path.

pub mod blocks;
mod heading;
pub mod options;
mod sentence;
mod window;

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::document::InputPage;
pub use options::{ChunkOptionError, ChunkOptions};

/// Every strategy's `STRATEGY_VERSION`.
pub const STRATEGY_VERSION: &str = "1.0";

/// The strategies this service runs.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Strategy {
    /// `token_recursive`: sliding token windows over pages joined by `"\n\n"` tokens.
    TokenRecursive,
    /// `token_fixed`: sliding token windows, pages joined without separator.
    TokenFixed,
    /// `paragraph_recursive`: windows snapped to paragraph ends.
    ParagraphRecursive,
    /// `sentence_window`: sentences packed into windows, sentence overlap.
    SentenceWindow,
    /// `page_aware`: never crosses a page.
    PageAware,
    /// `heading_aware`: sections by heading, atomic tables, code, and lists.
    HeadingAware,
}

impl Strategy {
    /// Every strategy, in the order above.
    pub const ALL: [Strategy; 6] = [
        Strategy::TokenRecursive,
        Strategy::TokenFixed,
        Strategy::ParagraphRecursive,
        Strategy::SentenceWindow,
        Strategy::PageAware,
        Strategy::HeadingAware,
    ];

    /// The registry name.
    pub fn as_str(self) -> &'static str {
        match self {
            Strategy::TokenRecursive => "token_recursive",
            Strategy::TokenFixed => "token_fixed",
            Strategy::ParagraphRecursive => "paragraph_recursive",
            Strategy::SentenceWindow => "sentence_window",
            Strategy::PageAware => "page_aware",
            Strategy::HeadingAware => "heading_aware",
        }
    }

    /// Parses a registry name; `None` for a strategy this service does not run.
    pub fn parse(value: &str) -> Option<Strategy> {
        Strategy::ALL.into_iter().find(|s| s.as_str() == value)
    }
}

/// One chunk (`ChunkPayload` without the fields the worker fills in: document, embedding
/// model, index version, hierarchy).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Chunk {
    /// Position in the document's chunk list.
    pub chunk_index: u64,
    /// The citation page.
    pub page_number: Option<i64>,
    /// The chunk text.
    pub text: String,
    /// Tokens in the chunk.
    pub token_count: u64,
    /// `page:<n>` or the heading path.
    pub section_path: Option<String>,
    /// The dominant block type.
    pub block_type: Option<String>,
}

pub(crate) fn count(n: usize) -> u64 {
    u64::try_from(n).unwrap_or(u64::MAX)
}

/// `dominant_page_number`: the page contributing most tokens; the earliest on ties.
pub(crate) fn dominant_page(window: &[(i64, u32)]) -> Option<i64> {
    let mut by_page: BTreeMap<i64, usize> = BTreeMap::new();
    for (page, _token) in window {
        *by_page.entry(*page).or_insert(0) += 1;
    }
    let mut best: Option<(i64, usize)> = None;
    for (page, tokens) in by_page {
        if best.is_none_or(|(_, most)| tokens > most) {
            best = Some((page, tokens));
        }
    }
    best.map(|(page, _)| page)
}

/// `sorted(pages, key=page_number)`: a stable sort.
pub(crate) fn ordered(pages: &[InputPage]) -> Vec<&InputPage> {
    let mut ordered: Vec<&InputPage> = pages.iter().collect();
    ordered.sort_by_key(|page| page.page_number);
    ordered
}

/// The chunks of `pages` with `options`.
pub fn chunk_pages(pages: &[InputPage], options: &ChunkOptions) -> Vec<Chunk> {
    match options.strategy {
        Strategy::TokenRecursive => window::token_stream_chunks(pages, options, true),
        Strategy::TokenFixed => window::token_stream_chunks(pages, options, false),
        Strategy::ParagraphRecursive => window::paragraph_recursive(pages, options),
        Strategy::SentenceWindow => sentence::sentence_window(pages, options),
        Strategy::PageAware => window::page_aware(pages, options),
        Strategy::HeadingAware => heading::heading_aware(pages, options),
    }
}

#[cfg(test)]
#[path = "mod_tests.rs"]
mod tests;
