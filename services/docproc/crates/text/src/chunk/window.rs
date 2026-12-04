//! Token-window strategies: `token_recursive`, `token_fixed`, `page_aware`, and
//! `paragraph_recursive` (`strategies/token_recursive.py`, `token_fixed.py`,
//! `page_aware.py`, `paragraph_recursive.py`).

use std::sync::LazyLock;

use regex::Regex;

use super::{count, dominant_page, ordered, Chunk, ChunkOptions};
use crate::document::InputPage;
use crate::pystr::python_strip;

/// `_PARA_SPLIT` of `paragraph_recursive.py` and `sentence_window.py`.
pub(crate) static PARA_SPLIT: LazyLock<Option<Regex>> =
    LazyLock::new(|| Regex::new(r"\n{2,}").ok());

/// `_PARA_SPLIT.split(text)`.
pub(crate) fn split_paragraphs(text: &str) -> Vec<&str> {
    match PARA_SPLIT.as_ref() {
        Some(regex) => regex.split(text).collect(),
        None => vec![text],
    }
}

fn chunk(
    index: usize,
    page_number: Option<i64>,
    text: String,
    tokens: usize,
    section_path: Option<String>,
    block_type: Option<&str>,
) -> Chunk {
    Chunk {
        chunk_index: count(index),
        page_number,
        text,
        token_count: count(tokens),
        section_path,
        block_type: block_type.map(str::to_string),
    }
}

/// `token_recursive` (`separator`: `"\n\n"` tokens between pages) and `token_fixed`.
pub(crate) fn token_stream_chunks(
    pages: &[InputPage],
    options: &ChunkOptions,
    separator: bool,
) -> Vec<Chunk> {
    let tokenizer = options.tokenizer;
    let separator_tokens = if separator {
        tokenizer.encode("\n\n")
    } else {
        Vec::new()
    };
    let mut stream: Vec<(i64, u32)> = Vec::new();
    for page in ordered(pages) {
        let text = python_strip(&page.text);
        if text.is_empty() {
            continue;
        }
        let tokens = tokenizer.encode(text);
        if tokens.is_empty() {
            continue;
        }
        if !stream.is_empty() && !separator_tokens.is_empty() {
            stream.extend(separator_tokens.iter().map(|t| (page.page_number, *t)));
        }
        stream.extend(tokens.into_iter().map(|t| (page.page_number, t)));
    }
    let stride = options.stride();
    let total = stream.len();
    let mut chunks = Vec::new();
    let mut cursor = 0;
    while cursor < total {
        let end = usize::min(cursor + options.chunk_size, total);
        let window = &stream[cursor..end];
        let tokens: Vec<u32> = window.iter().map(|(_, t)| *t).collect();
        let decoded = tokenizer.decode(&tokens);
        let text = python_strip(&decoded);
        let is_last = end == total;
        if text.is_empty() {
            if is_last {
                break;
            }
            cursor += stride;
            continue;
        }
        if is_last && !chunks.is_empty() && tokens.len() < options.min_tokens {
            break;
        }
        chunks.push(chunk(
            chunks.len(),
            dominant_page(window),
            text.to_string(),
            tokens.len(),
            None,
            None,
        ));
        if is_last {
            break;
        }
        cursor += stride;
    }
    chunks
}

/// `page_aware`: a page that fits is one chunk (its stripped text); a longer page is split
/// token-wise within the page.
pub(crate) fn page_aware(pages: &[InputPage], options: &ChunkOptions) -> Vec<Chunk> {
    let tokenizer = options.tokenizer;
    let stride = options.stride();
    let mut result: Vec<Chunk> = Vec::new();
    for page in ordered(pages) {
        let text = python_strip(&page.text);
        if text.is_empty() {
            continue;
        }
        let tokens = tokenizer.encode(text);
        if tokens.is_empty() {
            continue;
        }
        let section = format!("page:{}", page.page_number);
        if tokens.len() <= options.chunk_size {
            result.push(chunk(
                result.len(),
                Some(page.page_number),
                text.to_string(),
                tokens.len(),
                Some(section),
                Some("paragraph"),
            ));
            continue;
        }
        let total = tokens.len();
        let mut page_chunks: Vec<Chunk> = Vec::new();
        let mut cursor = 0;
        while cursor < total {
            let end = usize::min(cursor + options.chunk_size, total);
            let sub = &tokens[cursor..end];
            let decoded = tokenizer.decode(sub);
            let sub_text = python_strip(&decoded);
            let is_last = end == total;
            if sub_text.is_empty() {
                if is_last {
                    break;
                }
                cursor += stride;
                continue;
            }
            if is_last && !page_chunks.is_empty() && sub.len() < options.min_tokens {
                break;
            }
            page_chunks.push(chunk(
                result.len() + page_chunks.len(),
                Some(page.page_number),
                sub_text.to_string(),
                sub.len(),
                Some(section.clone()),
                Some("paragraph"),
            ));
            if is_last {
                break;
            }
            cursor += stride;
        }
        result.extend(page_chunks);
    }
    result
}

/// `paragraph_recursive`: windows end on the last paragraph end within the token limit when
/// that still advances past the overlap; otherwise at the limit.
pub(crate) fn paragraph_recursive(pages: &[InputPage], options: &ChunkOptions) -> Vec<Chunk> {
    let tokenizer = options.tokenizer;
    let mut stream: Vec<(i64, u32)> = Vec::new();
    let mut para_ends: Vec<usize> = Vec::new();
    for page in ordered(pages) {
        for paragraph in split_paragraphs(&page.text) {
            let text = python_strip(paragraph);
            if text.is_empty() {
                continue;
            }
            let tokens = tokenizer.encode(text);
            if tokens.is_empty() {
                continue;
            }
            stream.extend(tokens.into_iter().map(|t| (page.page_number, t)));
            para_ends.push(stream.len());
        }
    }
    let total = stream.len();
    let stride = options.stride();
    let overlap = options.overlap;
    let mut result: Vec<Chunk> = Vec::new();
    let mut cursor = 0;
    while cursor < total {
        let max_end = usize::min(cursor + options.chunk_size, total);
        // bisect_right(para_ends, max_end) - 1
        let after = para_ends.partition_point(|end| *end <= max_end);
        let end = match after.checked_sub(1).map(|index| para_ends[index]) {
            // `para_ends[idx] - overlap > cursor` (negative in Python when below the overlap).
            Some(boundary) if boundary > cursor && boundary.saturating_sub(overlap) > cursor => {
                boundary
            }
            _ => max_end,
        };
        let window = &stream[cursor..end];
        let tokens: Vec<u32> = window.iter().map(|(_, t)| *t).collect();
        let decoded = tokenizer.decode(&tokens);
        let text = python_strip(&decoded);
        let is_last = end >= total;
        if text.is_empty() {
            if is_last {
                break;
            }
            cursor += stride;
            continue;
        }
        if is_last && !result.is_empty() && tokens.len() < options.min_tokens {
            break;
        }
        result.push(chunk(
            result.len(),
            dominant_page(window),
            text.to_string(),
            tokens.len(),
            None,
            None,
        ));
        if is_last {
            break;
        }
        cursor = end - overlap;
    }
    result
}
