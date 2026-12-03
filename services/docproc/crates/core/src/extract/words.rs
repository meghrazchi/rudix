//! pdfplumber's `extract_text` without layout, as PyMuPDF's `Table.extract` calls it for
//! each cell: characters clustered into lines by `doctop` (tolerance 3), sorted by `x0`,
//! split into words at whitespace and at gaps over 3 points, words joined with a space and
//! lines with a newline. Ligatures are expanded. Horizontal text only.

use super::edges::{cluster_groups, TableChar};
use super::geometry::Rect;
use crate::ocr::quality::is_python_space;

const X_TOLERANCE: f64 = 3.0;
const Y_TOLERANCE: f64 = 3.0;

/// A table character with its `doctop` (top plus the page's offset in the document).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct DocChar {
    /// The character and its box.
    pub ch: TableChar,
    /// `top + page_height * page_index`, as PyMuPDF computes it.
    pub doctop: f64,
}

fn expand(c: char) -> &'static str {
    match c {
        '\u{fb00}' => "ff",
        '\u{fb03}' => "ffi",
        '\u{fb04}' => "ffl",
        '\u{fb01}' => "fi",
        '\u{fb02}' => "fl",
        '\u{fb06}' | '\u{fb05}' => "st",
        _ => "",
    }
}

#[derive(Clone)]
struct Word {
    text: String,
    doctop: f64,
}

fn begins_new_word(prev: &DocChar, curr: &DocChar) -> bool {
    let (a, c) = (&prev.ch.bbox, &curr.ch.bbox);
    c.x0 < a.x0 || c.x0 > a.x1 + X_TOLERANCE || c.y0 > a.y0 + Y_TOLERANCE
}

fn merge(chars: &[DocChar]) -> Option<Word> {
    let first = chars.first()?;
    let mut text = String::new();
    let mut bbox: Rect = first.ch.bbox;
    for c in chars {
        let expanded = expand(c.ch.c);
        if expanded.is_empty() {
            text.push(c.ch.c);
        } else {
            text.push_str(expanded);
        }
        bbox = bbox.union(&c.ch.bbox);
    }
    Some(Word {
        text,
        doctop: bbox.y0 + (first.doctop - first.ch.bbox.y0),
    })
}

fn words(chars: &[DocChar]) -> Vec<Word> {
    let mut ordered: Vec<DocChar> = Vec::with_capacity(chars.len());
    for mut line in cluster_groups(chars, |c| c.doctop, Y_TOLERANCE) {
        line.sort_by(|a, b| a.ch.bbox.x0.total_cmp(&b.ch.bbox.x0));
        ordered.extend(line);
    }
    let mut out = Vec::new();
    let mut current: Vec<DocChar> = Vec::new();
    for c in ordered {
        if is_python_space(c.ch.c) {
            out.extend(merge(&current));
            current.clear();
        } else if current.last().is_some_and(|last| begins_new_word(last, &c)) {
            out.extend(merge(&current));
            current = vec![c];
        } else {
            current.push(c);
        }
    }
    out.extend(merge(&current));
    out
}

/// The text of `chars` as pdfplumber's `extract_text` returns it.
pub fn extract_text(chars: &[DocChar]) -> String {
    let words = words(chars);
    let lines = cluster_groups(&words, |w| w.doctop, Y_TOLERANCE);
    lines
        .iter()
        .map(|line| {
            line.iter()
                .map(|w| w.text.as_str())
                .collect::<Vec<_>>()
                .join(" ")
        })
        .collect::<Vec<_>>()
        .join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ch(c: char, x0: f64, top: f64) -> DocChar {
        DocChar {
            ch: TableChar {
                c,
                bbox: Rect::new(x0, top, x0 + 5.0, top + 10.0),
            },
            doctop: top,
        }
    }

    fn line(text: &str, x: f64, top: f64) -> Vec<DocChar> {
        text.chars()
            .enumerate()
            .map(|(i, c)| ch(c, x + 5.0 * i as f64, top))
            .collect()
    }

    #[test]
    fn words_and_lines() {
        let mut chars = line("ab", 0.0, 100.0);
        chars.extend(line("cd", 20.0, 101.0)); // gap 10 > 3: new word, same line
        chars.extend(line("e f", 0.0, 120.0)); // the space splits
        chars.extend(line("\u{fb01}x", 0.0, 140.0));
        assert_eq!(extract_text(&chars), "ab cd\ne f\nfix");
    }

    #[test]
    fn unordered_input_is_sorted_and_steps_back_split() {
        let mut chars = line("yz", 10.0, 50.0);
        chars.extend(line("x", 4.0, 50.0));
        // Sorted by x0: x (4..9), y (10..15), z: one word.
        assert_eq!(extract_text(&chars), "xyz");
        let back = vec![ch('a', 10.0, 0.0), ch('b', 8.0, 2.0)];
        // Same line cluster; sorted b (8), a (10): contiguous.
        assert_eq!(extract_text(&back), "ba");
        assert_eq!(extract_text(&[]), "");
        let lower = vec![
            ch('a', 0.0, 0.0),
            ch('b', 5.0, 0.0),
            ch('c', 10.0, 3.5),
            ch('d', 20.0, 1.0),
        ];
        // One line cluster by chaining (0, 1, 3.5), but c's top is 3.5 below b's: new word.
        assert_eq!(extract_text(&lower), "ab c d");
    }
}
