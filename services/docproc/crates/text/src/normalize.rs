//! `backend/app/domains/documents/services/text_normalization.py`, step for step: null bytes,
//! line endings, invalid characters, horizontal whitespace runs, blank-line runs. Counts are
//! in code points, as Python's `len()` counts.

use serde::{Deserialize, Serialize};

use crate::document::InputPage;
use crate::pystr::{is_python_space, python_len};

/// `TextCleaningStats`, field for field.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct CleaningStats {
    /// Pages seen.
    pub pages_total: u64,
    /// Pages whose text changed.
    pub pages_modified: u64,
    /// `\0` characters removed.
    pub null_bytes_removed: u64,
    /// Control characters removed (C0 except `\n` and `\t`, DEL, C1).
    pub invalid_characters_removed: u64,
    /// Runs of horizontal whitespace other than a single space.
    pub whitespace_runs_collapsed: u64,
    /// Blank lines dropped after the first of a run.
    pub blank_lines_collapsed: u64,
    /// Characters before cleaning.
    pub chars_before: u64,
    /// Characters after cleaning.
    pub chars_after: u64,
}

impl CleaningStats {
    /// The statistics in the Python field order (for fingerprints).
    pub fn values(&self) -> [u64; 8] {
        [
            self.pages_total,
            self.pages_modified,
            self.null_bytes_removed,
            self.invalid_characters_removed,
            self.whitespace_runs_collapsed,
            self.blank_lines_collapsed,
            self.chars_before,
            self.chars_after,
        ]
    }

    fn add(&mut self, page: &CleaningStats) {
        self.pages_modified += page.pages_modified;
        self.null_bytes_removed += page.null_bytes_removed;
        self.invalid_characters_removed += page.invalid_characters_removed;
        self.whitespace_runs_collapsed += page.whitespace_runs_collapsed;
        self.blank_lines_collapsed += page.blank_lines_collapsed;
        self.chars_before += page.chars_before;
        self.chars_after += page.chars_after;
    }
}

/// One cleaned page (`ExtractedSection`).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct CleanedPage {
    /// The page number, unchanged.
    pub page_number: i64,
    /// The cleaned text.
    pub text: String,
    /// `len(text)` in code points.
    pub char_count: u64,
}

fn count(n: usize) -> u64 {
    u64::try_from(n).unwrap_or(u64::MAX)
}

/// `_strip_invalid_characters`: keeps `\n` and `\t`; drops code points below 32 and 127 to
/// 159 (surrogates cannot occur in a Rust string).
fn strip_invalid_characters(text: &str) -> (String, u64) {
    let mut removed = 0;
    let cleaned: String = text
        .chars()
        .filter(|&c| {
            if c == '\n' || c == '\t' {
                return true;
            }
            let code = u32::from(c);
            let keep = !(code < 32 || (127..=159).contains(&code));
            if !keep {
                removed += 1;
            }
            keep
        })
        .collect();
    (cleaned, removed)
}

fn is_horizontal(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\u{0c}' | '\u{0b}')
}

/// One line of `_normalize_whitespace`: runs of `[ \t\f\v]` become one space (counting the
/// runs that were not already a single space), then `strip()`.
fn normalize_line(line: &str) -> (String, u64) {
    let mut out = String::with_capacity(line.len());
    let mut runs = 0;
    let mut chars = line.chars().peekable();
    while let Some(c) = chars.next() {
        if !is_horizontal(c) {
            out.push(c);
            continue;
        }
        let mut single_space = c == ' ';
        while let Some(&next) = chars.peek() {
            if !is_horizontal(next) {
                break;
            }
            single_space = false;
            chars.next();
        }
        if !single_space {
            runs += 1;
        }
        out.push(' ');
    }
    (out.trim_matches(is_python_space).to_string(), runs)
}

/// `_normalize_whitespace`: per-line runs, then blank-line runs kept to one, then `strip()`.
fn normalize_whitespace(text: &str) -> (String, u64, u64) {
    let mut runs = 0;
    let mut blank_collapsed = 0;
    let mut kept: Vec<String> = Vec::new();
    let mut blank_streak = 0;
    for line in text.split('\n') {
        let (normalized, line_runs) = normalize_line(line);
        runs += line_runs;
        if normalized.is_empty() {
            blank_streak += 1;
            if blank_streak == 1 {
                kept.push(String::new());
            } else {
                blank_collapsed += 1;
            }
            continue;
        }
        blank_streak = 0;
        kept.push(normalized);
    }
    let joined = kept.join("\n");
    (
        joined.trim_matches(is_python_space).to_string(),
        runs,
        blank_collapsed,
    )
}

/// `clean_page_text`: the cleaned text and the page's statistics.
pub fn clean_page_text(text: &str) -> (String, CleaningStats) {
    let mut stats = CleaningStats {
        pages_total: 1,
        chars_before: count(python_len(text)),
        ..CleaningStats::default()
    };
    let without_nulls = text.replace('\0', "");
    stats.null_bytes_removed = stats.chars_before - count(python_len(&without_nulls));
    let newlines = without_nulls.replace("\r\n", "\n").replace('\r', "\n");
    let (valid, removed) = strip_invalid_characters(&newlines);
    stats.invalid_characters_removed = removed;
    let (cleaned, runs, blank) = normalize_whitespace(&valid);
    stats.whitespace_runs_collapsed = runs;
    stats.blank_lines_collapsed = blank;
    stats.chars_after = count(python_len(&cleaned));
    if cleaned != text {
        stats.pages_modified = 1;
    }
    (cleaned, stats)
}

/// `clean_extracted_sections`: every page cleaned, in input order, and the summed statistics.
pub fn clean_sections(pages: &[InputPage]) -> (Vec<CleanedPage>, CleaningStats) {
    let mut total = CleaningStats {
        pages_total: count(pages.len()),
        ..CleaningStats::default()
    };
    let cleaned = pages
        .iter()
        .map(|page| {
            let (text, stats) = clean_page_text(&page.text);
            total.add(&stats);
            CleanedPage {
                page_number: page.page_number,
                char_count: count(python_len(&text)),
                text,
            }
        })
        .collect();
    (cleaned, total)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cleans_like_python() {
        let (text, stats) = clean_page_text("  a\u{0}\tb  \r\n\r\n\r\n c\u{7}\u{85}d \u{a0}\n");
        assert_eq!(text, "a b\n\ncd");
        assert_eq!(stats.null_bytes_removed, 1);
        assert_eq!(stats.invalid_characters_removed, 2);
        assert_eq!(stats.blank_lines_collapsed, 1);
        assert_eq!(stats.whitespace_runs_collapsed, 3);
        assert_eq!(stats.pages_modified, 1);
        assert_eq!(stats.chars_after, 7);
    }

    #[test]
    fn unchanged_text_is_not_modified() {
        let (text, stats) = clean_page_text("plain text");
        assert_eq!(text, "plain text");
        assert_eq!(stats.pages_modified, 0);
        assert_eq!(stats.values()[0], 1);
    }

    #[test]
    fn sums_pages() {
        let pages = vec![
            InputPage {
                page_number: 2,
                text: "a\t\tb".to_string(),
            },
            InputPage {
                page_number: 1,
                text: "ok".to_string(),
            },
        ];
        let (cleaned, stats) = clean_sections(&pages);
        assert_eq!(cleaned[0].page_number, 2);
        assert_eq!(cleaned[0].text, "a b");
        assert_eq!(cleaned[1].char_count, 2);
        assert_eq!(stats.pages_total, 2);
        assert_eq!(stats.pages_modified, 1);
        assert_eq!(stats.whitespace_runs_collapsed, 1);
    }
}
