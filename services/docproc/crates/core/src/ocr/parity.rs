//! OCR parity against the Python goldens (`backend/tests/fixtures/docproc_corpus/golden`):
//! character error rate per page, with the threshold per language that R15-04 accepts.
//!
//! Two engines that both run Tesseract still differ in rasterization (PDFium against MuPDF)
//! and in how lines are joined, so the rate is computed on whitespace-normalized text
//! (`normalized_cer`); the raw rate (`character_error_rate`) is reported alongside.

use super::quality::is_python_space;

/// The largest normalized character error rate a page may have, per Tesseract language.
/// Languages not listed use [`DEFAULT_CER_THRESHOLD`].
pub const CER_THRESHOLDS: [(&str, f64); 4] =
    [("eng", 0.02), ("deu", 0.02), ("spa", 0.02), ("fra", 0.02)];

/// Threshold for languages outside [`CER_THRESHOLDS`].
pub const DEFAULT_CER_THRESHOLD: f64 = 0.02;

/// The threshold for a `+`-joined language string: the most lenient of its languages.
pub fn cer_threshold(languages: &str) -> f64 {
    languages
        .split('+')
        .map(|code| {
            CER_THRESHOLDS
                .iter()
                .find(|(known, _)| *known == code)
                .map_or(DEFAULT_CER_THRESHOLD, |(_, threshold)| *threshold)
        })
        .fold(0.0, f64::max)
}

/// Levenshtein distance over Unicode scalar values (two rows, `O(n * m)` time).
pub fn edit_distance(left: &[char], right: &[char]) -> usize {
    if left.is_empty() {
        return right.len();
    }
    let mut previous: Vec<usize> = (0..=right.len()).collect();
    let mut current = vec![0; right.len() + 1];
    for (i, a) in left.iter().enumerate() {
        current[0] = i + 1;
        for (j, b) in right.iter().enumerate() {
            let substitution = previous[j] + usize::from(a != b);
            current[j + 1] = substitution.min(previous[j + 1] + 1).min(current[j] + 1);
        }
        std::mem::swap(&mut previous, &mut current);
    }
    previous[right.len()]
}

/// Edit distance divided by the expected length; 0 when both are empty, 1 when only the
/// expected text is empty.
pub fn character_error_rate(expected: &str, actual: &str) -> f64 {
    let expected: Vec<char> = expected.chars().collect();
    let actual: Vec<char> = actual.chars().collect();
    if expected.is_empty() {
        return if actual.is_empty() { 0.0 } else { 1.0 };
    }
    edit_distance(&expected, &actual) as f64 / expected.len() as f64
}

/// Collapses every whitespace run (Python `isspace`) to one space and trims the ends.
pub fn normalize_whitespace(text: &str) -> String {
    text.split(is_python_space)
        .filter(|word| !word.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// [`character_error_rate`] of the whitespace-normalized texts.
pub fn normalized_cer(expected: &str, actual: &str) -> f64 {
    character_error_rate(
        &normalize_whitespace(expected),
        &normalize_whitespace(actual),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn edit_distance_counts_insertions_deletions_and_substitutions() {
        let chars = |s: &str| s.chars().collect::<Vec<_>>();
        assert_eq!(edit_distance(&chars("kitten"), &chars("sitting")), 3);
        assert_eq!(edit_distance(&chars(""), &chars("abc")), 3);
        assert_eq!(edit_distance(&chars("abc"), &chars("")), 3);
        assert_eq!(edit_distance(&chars("Grüße"), &chars("Grusse")), 2);
    }

    #[test]
    fn rates_and_normalization() {
        assert_eq!(character_error_rate("", ""), 0.0);
        assert_eq!(character_error_rate("", "x"), 1.0);
        assert_eq!(character_error_rate("abcd", "abce"), 0.25);
        assert_eq!(normalize_whitespace("  a\n b\t\u{1c}c "), "a b c");
        assert_eq!(normalized_cer("a\nb", "a b"), 0.0);
        assert!(character_error_rate("a\nb", "a b") > 0.0);
    }

    #[test]
    fn thresholds_take_the_most_lenient_language() {
        assert_eq!(cer_threshold("eng"), 0.02);
        assert_eq!(cer_threshold("ara"), DEFAULT_CER_THRESHOLD);
        assert_eq!(cer_threshold("eng+deu"), 0.02);
    }
}
