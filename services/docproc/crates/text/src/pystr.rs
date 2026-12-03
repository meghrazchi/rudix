//! Python `str` behaviour the ports depend on: whitespace, `strip`, `splitlines`, `len`.

pub use docproc_core::ocr::quality::{is_python_space, python_len, python_strip};

/// Python's `str.splitlines()` boundaries: `\n`, `\r`, `\r\n`, `\v`, `\f`, U+001C to U+001E,
/// U+0085, U+2028, U+2029.
pub fn is_line_boundary(c: char) -> bool {
    matches!(
        c,
        '\n' | '\r'
            | '\u{0b}'
            | '\u{0c}'
            | '\u{1c}'
            | '\u{1d}'
            | '\u{1e}'
            | '\u{85}'
            | '\u{2028}'
            | '\u{2029}'
    )
}

/// Python's `str.splitlines()` (no `keepends`): no trailing empty line after a final
/// boundary, and `\r\n` is one boundary.
pub fn python_splitlines(text: &str) -> Vec<&str> {
    let mut lines = Vec::new();
    let mut start = 0;
    let mut chars = text.char_indices().peekable();
    while let Some((index, c)) = chars.next() {
        if !is_line_boundary(c) {
            continue;
        }
        lines.push(&text[start..index]);
        let mut end = index + c.len_utf8();
        if c == '\r' {
            if let Some(&(next, '\n')) = chars.peek() {
                chars.next();
                end = next + 1;
            }
        }
        start = end;
    }
    if start < text.len() {
        lines.push(&text[start..]);
    }
    lines
}

/// The length of `c` in bytes, for advancing a byte offset one character.
pub fn char_len_at(text: &str, offset: usize) -> usize {
    text[offset..].chars().next().map_or(1, char::len_utf8)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splitlines_matches_python() {
        assert_eq!(python_splitlines(""), Vec::<&str>::new());
        assert_eq!(python_splitlines("a\n"), vec!["a"]);
        assert_eq!(python_splitlines("a\n\nb"), vec!["a", "", "b"]);
        assert_eq!(python_splitlines("a\r\nb\rc"), vec!["a", "b", "c"]);
        assert_eq!(
            python_splitlines("a\u{2028}b\u{85}c\u{0b}d"),
            vec!["a", "b", "c", "d"]
        );
        assert_eq!(python_splitlines("a\r"), vec!["a"]);
        assert_eq!(python_splitlines("\n"), vec![""]);
        assert_eq!(python_splitlines("\u{1f}x"), vec!["\u{1f}x"]);
    }

    #[test]
    fn char_len_advances_one_character() {
        assert_eq!(char_len_at("é!", 0), 2);
        assert_eq!(char_len_at("a", 0), 1);
        assert_eq!(char_len_at("a", 1), 1);
    }
}
