//! `sentence_window` (`strategies/sentence_window.py`): sentences packed into token windows
//! with sentence-level overlap; a sentence longer than a window is split token-wise.

use std::sync::LazyLock;

use regex::Regex;

use super::window::split_paragraphs;
use super::{count, dominant_page, ordered, Chunk, ChunkOptions};
use crate::document::InputPage;
use crate::pystr::{is_python_space, python_strip};

/// A Unicode decimal digit (Python's `\d` in a `str` pattern).
static DECIMAL: LazyLock<Option<Regex>> = LazyLock::new(|| Regex::new(r"\A\d").ok());

fn starts_sentence(rest: &str) -> bool {
    let Some(first) = rest.chars().next() else {
        return false;
    };
    first.is_ascii_uppercase()
        || first == '"'
        || first == '\''
        || DECIMAL.as_ref().is_some_and(|digit| digit.is_match(rest))
}

/// `_SENTENCE_END.split(text)` for `(?<=[.!?…])\s+(?=[A-Z\d"'])`: a whitespace run right
/// after `.`, `!`, `?`, or `…` splits when the character after the whole run starts a
/// sentence (a shorter run would leave whitespace next, which never does).
pub(crate) fn split_sentence_ends(text: &str) -> Vec<&str> {
    let mut parts = Vec::new();
    let mut part_start = 0;
    let mut previous: Option<char> = None;
    let mut chars = text.char_indices().peekable();
    while let Some((index, c)) = chars.next() {
        let after_terminator = matches!(previous, Some('.' | '!' | '?' | '…'));
        previous = Some(c);
        if !(after_terminator && is_python_space(c)) {
            continue;
        }
        let mut run_end = index + c.len_utf8();
        while let Some(&(next_index, next)) = chars.peek() {
            if !is_python_space(next) {
                break;
            }
            run_end = next_index + next.len_utf8();
            previous = Some(next);
            chars.next();
        }
        if starts_sentence(&text[run_end..]) {
            parts.push(&text[part_start..index]);
            part_start = run_end;
        }
    }
    parts.push(&text[part_start..]);
    parts
}

/// `_split_sentences`: paragraphs, then sentences, each stripped, empty ones dropped.
fn split_sentences(text: &str) -> Vec<&str> {
    let mut sentences = Vec::new();
    for paragraph in split_paragraphs(text) {
        let paragraph = python_strip(paragraph);
        if paragraph.is_empty() {
            continue;
        }
        for part in split_sentence_ends(paragraph) {
            let sentence = python_strip(part);
            if !sentence.is_empty() {
                sentences.push(sentence);
            }
        }
    }
    sentences
}

/// `TextUnit`.
#[derive(Clone, Debug)]
struct Unit {
    page_number: i64,
    text: String,
    tokens: Vec<u32>,
}

/// `overlap_tail`: the shortest suffix holding at least `overlap` tokens (all units when
/// they hold fewer; none when `overlap` is 0).
fn overlap_tail(units: &[Unit], overlap: usize) -> Vec<Unit> {
    if units.is_empty() || overlap == 0 {
        return Vec::new();
    }
    let mut accumulated = 0;
    let mut start = units.len();
    while start > 0 && accumulated < overlap {
        start -= 1;
        accumulated += units[start].tokens.len();
    }
    units[start..].to_vec()
}

fn payload(buffer: &[Unit], index: usize) -> Chunk {
    let tagged: Vec<(i64, u32)> = buffer
        .iter()
        .flat_map(|u| u.tokens.iter().map(move |t| (u.page_number, *t)))
        .collect();
    Chunk {
        chunk_index: count(index),
        page_number: dominant_page(&tagged),
        text: buffer
            .iter()
            .map(|u| u.text.as_str())
            .collect::<Vec<_>>()
            .join(" "),
        token_count: count(tagged.len()),
        section_path: None,
        block_type: None,
    }
}

fn token_split(unit: &Unit, options: &ChunkOptions) -> Vec<Unit> {
    let stride = options.stride();
    let total = unit.tokens.len();
    let mut result = Vec::new();
    let mut cursor = 0;
    while cursor < total {
        let end = usize::min(cursor + options.chunk_size, total);
        let sub = &unit.tokens[cursor..end];
        let decoded = options.tokenizer.decode(sub);
        let text = python_strip(&decoded);
        if !text.is_empty() {
            result.push(Unit {
                page_number: unit.page_number,
                text: text.to_string(),
                tokens: sub.to_vec(),
            });
        }
        if end == total {
            break;
        }
        cursor += stride;
    }
    result
}

/// The `sentence_window` chunks of `pages`.
pub(crate) fn sentence_window(pages: &[InputPage], options: &ChunkOptions) -> Vec<Chunk> {
    let mut units: Vec<Unit> = Vec::new();
    for page in ordered(pages) {
        for sentence in split_sentences(&page.text) {
            let tokens = options.tokenizer.encode(sentence);
            if !tokens.is_empty() {
                units.push(Unit {
                    page_number: page.page_number,
                    text: sentence.to_string(),
                    tokens,
                });
            }
        }
    }
    let mut result: Vec<Chunk> = Vec::new();
    let mut buffer: Vec<Unit> = Vec::new();
    let mut buffer_tokens = 0;
    let flush = |result: &mut Vec<Chunk>, buffer: &mut Vec<Unit>, buffer_tokens: &mut usize| {
        result.push(payload(buffer, result.len()));
        *buffer = overlap_tail(buffer, options.overlap);
        *buffer_tokens = buffer.iter().map(|u| u.tokens.len()).sum();
    };
    for unit in units {
        if unit.tokens.len() > options.chunk_size {
            if !buffer.is_empty() {
                flush(&mut result, &mut buffer, &mut buffer_tokens);
            }
            for sub in token_split(&unit, options) {
                result.push(Chunk {
                    chunk_index: count(result.len()),
                    page_number: Some(sub.page_number),
                    token_count: count(sub.tokens.len()),
                    text: sub.text,
                    section_path: None,
                    block_type: None,
                });
            }
            continue;
        }
        if buffer_tokens + unit.tokens.len() > options.chunk_size && !buffer.is_empty() {
            flush(&mut result, &mut buffer, &mut buffer_tokens);
        }
        buffer_tokens += unit.tokens.len();
        buffer.push(unit);
    }
    if !buffer.is_empty() && (result.is_empty() || buffer_tokens >= options.min_tokens) {
        flush(&mut result, &mut buffer, &mut buffer_tokens);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_like_the_python_pattern() {
        assert_eq!(
            split_sentence_ends("One. Two!  three? Four… \"Five\" 6 ok.  'Seven'"),
            vec!["One.", "Two!  three?", "Four…", "\"Five\" 6 ok.", "'Seven'"]
        );
        assert_eq!(
            split_sentence_ends("End.\u{3000}٣ next"),
            vec!["End.", "٣ next"]
        );
        assert_eq!(
            split_sentence_ends("No split.\n\nx"),
            vec!["No split.\n\nx"]
        );
        assert_eq!(split_sentence_ends("Trailing. "), vec!["Trailing. "]);
        assert_eq!(split_sentence_ends(""), vec![""]);
    }

    #[test]
    fn overlap_tail_keeps_enough_tokens() {
        let unit = |n: usize| Unit {
            page_number: 1,
            text: String::new(),
            tokens: vec![0; n],
        };
        let units = vec![unit(3), unit(2), unit(4)];
        assert_eq!(overlap_tail(&units, 5).len(), 2);
        assert_eq!(overlap_tail(&units, 50).len(), 3);
        assert!(overlap_tail(&units, 0).is_empty());
        assert!(overlap_tail(&[], 5).is_empty());
    }
}
