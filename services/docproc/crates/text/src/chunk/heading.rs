//! `heading_aware` (`strategies/heading_aware.py`): flush at every heading, keep tables, code,
//! and lists whole when they fit, carry token overlap within a section.

use super::blocks::{dominant_block_type, parse_blocks, Block, SectionTracker, HEADING};
use super::{count, dominant_page, ordered, Chunk, ChunkOptions};
use crate::document::InputPage;
use crate::pystr::python_strip;

struct Buffer {
    blocks: Vec<Block>,
    tokens: Vec<(i64, u32)>,
    section: Option<String>,
}

fn non_empty(path: String) -> Option<String> {
    (!path.is_empty()).then_some(path)
}

fn emit(buffer: &Buffer, index: usize) -> Chunk {
    Chunk {
        chunk_index: count(index),
        page_number: dominant_page(&buffer.tokens),
        text: buffer
            .blocks
            .iter()
            .map(|b| b.text.as_str())
            .collect::<Vec<_>>()
            .join("\n\n"),
        token_count: count(buffer.tokens.len()),
        section_path: buffer.section.clone().filter(|s| !s.is_empty()),
        block_type: Some(dominant_block_type(&buffer.blocks).to_string()),
    }
}

/// `flush(carry_tokens)`: emits the buffer, then keeps the last `carry` tokens as one
/// synthetic block when their text is not blank.
fn flush(result: &mut Vec<Chunk>, buffer: &mut Buffer, carry: usize, options: &ChunkOptions) {
    let Some(last) = buffer.blocks.last().cloned() else {
        return;
    };
    result.push(emit(buffer, result.len()));
    if carry > 0 && !buffer.tokens.is_empty() {
        let start = buffer.tokens.len().saturating_sub(carry);
        let overlap: Vec<(i64, u32)> = buffer.tokens[start..].to_vec();
        let ids: Vec<u32> = overlap.iter().map(|(_, t)| *t).collect();
        let decoded = options.tokenizer.decode(&ids);
        let text = python_strip(&decoded);
        if !text.is_empty() {
            // `dominant_page_number(...) or buf_blocks[-1].page_number`: Python's `or` also
            // replaces a page number 0.
            let page_number = dominant_page(&overlap)
                .filter(|page| *page != 0)
                .unwrap_or(last.page_number);
            buffer.blocks = vec![Block {
                page_number,
                text: text.to_string(),
                block_type: last.block_type,
                heading_level: None,
            }];
            buffer.tokens = overlap;
            return;
        }
    }
    buffer.blocks.clear();
    buffer.tokens.clear();
}

fn token_split_block(
    block: &Block,
    section: Option<String>,
    start_index: usize,
    options: &ChunkOptions,
) -> Vec<Chunk> {
    let stride = options.stride();
    let tokens = options.tokenizer.encode(&block.text);
    let total = tokens.len();
    let mut result = Vec::new();
    let mut cursor = 0;
    while cursor < total {
        let end = usize::min(cursor + options.chunk_size, total);
        let sub = &tokens[cursor..end];
        let decoded = options.tokenizer.decode(sub);
        let text = python_strip(&decoded);
        if !text.is_empty() {
            result.push(Chunk {
                chunk_index: count(start_index + result.len()),
                page_number: Some(block.page_number),
                text: text.to_string(),
                token_count: count(sub.len()),
                section_path: section.clone(),
                block_type: Some(block.block_type.to_string()),
            });
        }
        if end == total {
            break;
        }
        cursor += stride;
    }
    result
}

/// The `heading_aware` chunks of `pages`.
pub(crate) fn heading_aware(pages: &[InputPage], options: &ChunkOptions) -> Vec<Chunk> {
    let mut blocks: Vec<Block> = Vec::new();
    for page in ordered(pages) {
        let text = python_strip(&page.text);
        if !text.is_empty() {
            blocks.extend(parse_blocks(page.page_number, text));
        }
    }
    let mut result: Vec<Chunk> = Vec::new();
    let mut tracker = SectionTracker::default();
    let mut buffer = Buffer {
        blocks: Vec::new(),
        tokens: Vec::new(),
        section: None,
    };
    for block in blocks {
        if block.block_type == HEADING {
            flush(&mut result, &mut buffer, 0, options);
            tracker.update(block.heading_level.unwrap_or(1), &block.text);
            buffer.section = non_empty(tracker.path());
            let ids = options.tokenizer.encode(&block.text);
            if !ids.is_empty() {
                buffer
                    .tokens
                    .extend(ids.into_iter().map(|t| (block.page_number, t)));
                buffer.blocks.push(block);
            }
            continue;
        }
        let ids = options.tokenizer.encode(&block.text);
        if ids.is_empty() {
            continue;
        }
        let section = non_empty(tracker.path());
        if ids.len() > options.chunk_size {
            if !buffer.blocks.is_empty() {
                flush(&mut result, &mut buffer, 0, options);
            }
            let split = token_split_block(&block, section, result.len(), options);
            result.extend(split);
            continue;
        }
        if buffer.tokens.len() + ids.len() > options.chunk_size && !buffer.blocks.is_empty() {
            flush(&mut result, &mut buffer, options.overlap, options);
            if buffer.section.as_deref().is_none_or(str::is_empty) {
                buffer.section = section.clone();
            }
        }
        buffer
            .tokens
            .extend(ids.into_iter().map(|t| (block.page_number, t)));
        buffer.blocks.push(block);
        if buffer.section.as_deref().is_none_or(str::is_empty) {
            buffer.section = section;
        }
    }
    if !buffer.blocks.is_empty() {
        flush(&mut result, &mut buffer, 0, options);
    }
    result
}
