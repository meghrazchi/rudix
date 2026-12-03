//! `strategies/blocks.py`: page text to typed blocks (heading, paragraph, table, code,
//! list) and the heading path tracker.
//!
//! The patterns are the Python ones with `\s` widened by U+001C to U+001F (Python's `\s`
//! counts them as space); `\d` is the Unicode decimal digit class in both.

use std::sync::LazyLock;

use regex::Regex;

use crate::pystr::{python_splitlines, python_strip};

/// `BLOCK_PARAGRAPH`.
pub const PARAGRAPH: &str = "paragraph";
/// `BLOCK_HEADING`.
pub const HEADING: &str = "heading";
/// `BLOCK_TABLE`.
pub const TABLE: &str = "table";
/// `BLOCK_CODE`.
pub const CODE: &str = "code";
/// `BLOCK_LIST`.
pub const LIST: &str = "list";

struct Patterns {
    atx: Regex,
    caps: Regex,
    setext_h1: Regex,
    setext_h2: Regex,
    fence: Regex,
    table_row: Regex,
    bullet: Regex,
    numbered: Regex,
}

const S: &str = r"[\s\x1c-\x1f]";
const NOT_S: &str = r"[^\s\x1c-\x1f]";

fn compile() -> Option<Patterns> {
    let re = |pattern: String| Regex::new(&pattern).ok();
    Some(Patterns {
        atx: re(format!(r"^(#{{1,6}}){S}+(.+?)(?:{S}+#+)?{S}*$"))?,
        caps: re(r"^[A-Z][A-Z0-9 ,.:;/&()\-]{1,79}$".to_string())?,
        setext_h1: re(format!(r"^=+{S}*$"))?,
        setext_h2: re(format!(r"^-+{S}*$"))?,
        fence: re(r"^(`{3,}|~{3,})".to_string())?,
        table_row: re(format!(r"{NOT_S}.*\|.*{NOT_S}"))?,
        bullet: re(format!(r"^{S}*[-*+•]{S}+"))?,
        numbered: re(format!(r"^{S}*\d+[.):\s\x1c-\x1f]{S}+"))?,
    })
}

static PATTERNS: LazyLock<Option<Patterns>> = LazyLock::new(compile);

/// One block of a page.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Block {
    /// The page the block is on.
    pub page_number: i64,
    /// The block text (stripped).
    pub text: String,
    /// One of the block type constants.
    pub block_type: &'static str,
    /// 1 to 6 for headings.
    pub heading_level: Option<usize>,
}

/// `SectionTracker`: the heading stack as a `" > "` path.
#[derive(Clone, Debug, Default)]
pub struct SectionTracker {
    stack: Vec<(usize, String)>,
}

impl SectionTracker {
    /// A heading at `level`: deeper or equal entries are dropped first.
    pub fn update(&mut self, level: usize, heading: &str) {
        self.stack.retain(|(entry, _)| *entry < level);
        self.stack.push((level, python_strip(heading).to_string()));
    }

    /// The current path (`""` without headings).
    pub fn path(&self) -> String {
        self.stack
            .iter()
            .map(|(_, heading)| heading.as_str())
            .collect::<Vec<_>>()
            .join(" > ")
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum State {
    Normal,
    CodeFence,
    Table,
    List,
}

struct Parser<'a> {
    page_number: i64,
    blocks: Vec<Block>,
    buffer: Vec<&'a str>,
}

impl<'a> Parser<'a> {
    fn flush(&mut self, block_type: &'static str) {
        let joined = self.buffer.join("\n");
        let text = python_strip(&joined);
        if !text.is_empty() {
            self.blocks.push(Block {
                page_number: self.page_number,
                text: text.to_string(),
                block_type,
                heading_level: None,
            });
        }
        self.buffer.clear();
    }

    fn flush_paragraph(&mut self) {
        if !self.buffer.is_empty() {
            self.flush(PARAGRAPH);
        }
    }

    fn heading(&mut self, text: &str, level: usize) {
        self.blocks.push(Block {
            page_number: self.page_number,
            text: text.to_string(),
            block_type: HEADING,
            heading_level: Some(level),
        });
    }
}

/// `parse_blocks`: the line state machine of the Python parser.
pub fn parse_blocks(page_number: i64, text: &str) -> Vec<Block> {
    let Some(p) = PATTERNS.as_ref() else {
        return Vec::new();
    };
    let lines = python_splitlines(text);
    let mut parser = Parser {
        page_number,
        blocks: Vec::new(),
        buffer: Vec::new(),
    };
    let mut state = State::Normal;
    let mut fence_marker = String::new();
    let mut i = 0;
    while i < lines.len() {
        let line = lines[i];
        let stripped = python_strip(line);
        if state == State::CodeFence {
            parser.buffer.push(line);
            if p.fence.is_match(stripped) && stripped.starts_with(fence_marker.as_str()) {
                parser.flush(CODE);
                state = State::Normal;
                fence_marker.clear();
            }
            i += 1;
            continue;
        }
        if state == State::Table {
            if p.table_row.is_match(stripped)
                || (stripped.starts_with('|') && stripped.ends_with('|'))
            {
                parser.buffer.push(line);
                i += 1;
                continue;
            }
            parser.flush(TABLE);
            state = State::Normal;
        }
        if state == State::List {
            let indented = !stripped.is_empty() && line.starts_with(' ');
            if p.bullet.is_match(line) || p.numbered.is_match(line) || indented {
                parser.buffer.push(line);
                i += 1;
                continue;
            }
            parser.flush(LIST);
            state = State::Normal;
        }
        if stripped.is_empty() {
            parser.flush_paragraph();
            i += 1;
            continue;
        }
        if let Some(fence) = p.fence.captures(stripped).and_then(|c| c.get(1)) {
            parser.flush_paragraph();
            state = State::CodeFence;
            fence_marker = fence.as_str().chars().take(3).collect();
            parser.buffer.push(line);
            i += 1;
            continue;
        }
        if i + 1 < lines.len() {
            let next = python_strip(lines[i + 1]);
            let level = if p.setext_h1.is_match(next) {
                Some(1)
            } else if p.setext_h2.is_match(next) {
                Some(2)
            } else {
                None
            };
            if let Some(level) = level {
                parser.flush_paragraph();
                parser.heading(stripped, level);
                i += 2;
                continue;
            }
        }
        if let Some(captures) = p.atx.captures(stripped) {
            let level = captures.get(1).map_or(1, |m| m.as_str().len());
            let heading = captures.get(2).map_or("", |m| m.as_str());
            parser.flush_paragraph();
            parser.heading(python_strip(heading), level);
            i += 1;
            continue;
        }
        if p.caps.is_match(stripped) && stripped.chars().count() <= 80 {
            parser.flush_paragraph();
            parser.heading(stripped, 2);
            i += 1;
            continue;
        }
        if p.table_row.is_match(stripped) {
            parser.flush_paragraph();
            state = State::Table;
            parser.buffer.push(line);
            i += 1;
            continue;
        }
        if p.bullet.is_match(line) || p.numbered.is_match(line) {
            parser.flush_paragraph();
            state = State::List;
            parser.buffer.push(line);
            i += 1;
            continue;
        }
        parser.buffer.push(line);
        i += 1;
    }
    match state {
        State::CodeFence => parser.flush(CODE),
        State::Table => parser.flush(TABLE),
        State::List => parser.flush(LIST),
        State::Normal => parser.flush_paragraph(),
    }
    parser.blocks
}

/// `dominant_block_type`: code, then table, list, heading, paragraph.
pub fn dominant_block_type(blocks: &[Block]) -> &'static str {
    [CODE, TABLE, LIST, HEADING]
        .into_iter()
        .find(|kind| blocks.iter().any(|b| b.block_type == *kind))
        .unwrap_or(PARAGRAPH)
}

#[cfg(test)]
#[path = "blocks_tests.rs"]
mod tests;
