//! OCR confidence: the Python character-density heuristic (kept bit for bit, so the F299
//! `OcrQualityStatus` thresholds classify a page the same way on both engines) and the
//! confidence Tesseract reports for its own words.

/// Python's `str.isspace`: Unicode `White_Space` plus the four ASCII separators U+001C to
/// U+001F, which Rust's `char::is_whitespace` leaves out.
pub fn is_python_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Python's `str.strip()` with no argument.
pub fn python_strip(text: &str) -> &str {
    text.trim_matches(is_python_space)
}

/// Character count as Python's `len()` (code points).
pub fn python_len(text: &str) -> usize {
    text.chars().count()
}

const HIGH_QUALITY_CHAR_THRESHOLD: f64 = 100.0;
const MEDIUM_QUALITY_CHAR_THRESHOLD: f64 = 30.0;

/// `_char_density_confidence` of `backend/app/domains/documents/services/ocr_service.py`,
/// with the same operation order so the floats are identical (not rounded).
pub fn char_density_confidence(text: &str) -> f64 {
    let count = python_len(python_strip(text)) as f64;
    if count >= HIGH_QUALITY_CHAR_THRESHOLD {
        return f64::min(1.0, 0.7 + count / (HIGH_QUALITY_CHAR_THRESHOLD * 10.0));
    }
    if count >= MEDIUM_QUALITY_CHAR_THRESHOLD {
        return 0.4
            + (count - MEDIUM_QUALITY_CHAR_THRESHOLD)
                / (HIGH_QUALITY_CHAR_THRESHOLD - MEDIUM_QUALITY_CHAR_THRESHOLD)
                * 0.3;
    }
    if count > 0.0 {
        return count / MEDIUM_QUALITY_CHAR_THRESHOLD * 0.4;
    }
    0.0
}

/// Python's `round(value, 3)`: the decimal rounding of the exact binary value, ties to
/// even. Rust's fixed-precision formatting rounds the same exact value the same way.
pub fn round3(value: f64) -> f64 {
    if !value.is_finite() {
        return 0.0;
    }
    format!("{value:.3}").parse().unwrap_or(0.0)
}

/// Tesseract's mean word confidence (0 to 100, from `MeanTextConf`) as 0 to 1, rounded to
/// three places; `None` for a page without recognized text, where Tesseract reports 0.
pub fn tesseract_confidence(mean_text_conf: i32, text: &str) -> Option<f64> {
    if python_strip(text).is_empty() {
        return None;
    }
    Some(round3(f64::from(mean_text_conf.clamp(0, 100)) / 100.0))
}

/// The mean of `values` rounded to three places, as the Python path averages page
/// confidences; `None` when there is none.
pub fn rounded_mean(values: &[f64]) -> Option<f64> {
    if values.is_empty() {
        return None;
    }
    // Python's sum() adds left to right; so does this fold.
    let total = values.iter().fold(0.0_f64, |sum, value| sum + value);
    Some(round3(total / values.len() as f64))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strip_and_len_follow_python() {
        assert_eq!(python_strip("\u{1c} a b \u{3000}\n"), "a b");
        assert_eq!(python_len("äöü"), 3);
        assert!(is_python_space('\u{1f}'));
        assert!(!is_python_space('x'));
    }

    #[test]
    fn density_matches_python_values() {
        // Values computed with the Python implementation.
        assert_eq!(char_density_confidence(""), 0.0);
        assert_eq!(char_density_confidence("   "), 0.0);
        assert_eq!(char_density_confidence(&"a".repeat(15)), 15.0 / 30.0 * 0.4);
        assert_eq!(
            char_density_confidence(&"a".repeat(50)),
            0.4 + (50.0 - 30.0) / (100.0 - 30.0) * 0.3
        );
        assert_eq!(
            char_density_confidence(&"a".repeat(100)),
            0.7 + 100.0 / 1000.0
        );
        assert_eq!(char_density_confidence(&"a".repeat(527)), 1.0);
        assert_eq!(round3(char_density_confidence(&"a".repeat(50))), 0.486);
        assert_eq!(round3(char_density_confidence(&"a".repeat(7))), 0.093);
    }

    #[test]
    fn rounding_is_half_even_on_the_binary_value() {
        assert_eq!(round3(0.0005), 0.001); // binary value just above the tie
        assert_eq!(round3(0.0015), 0.002);
        assert_eq!(round3(0.0025), 0.003);
        assert_eq!(round3(2.675), 2.675);
        assert_eq!(round3(0.12345), 0.123);
        assert_eq!(round3(f64::NAN), 0.0);
        assert_eq!(round3(f64::INFINITY), 0.0);
    }

    #[test]
    fn tesseract_confidence_is_scaled_and_clamped() {
        assert_eq!(tesseract_confidence(91, "text"), Some(0.91));
        assert_eq!(tesseract_confidence(150, "text"), Some(1.0));
        assert_eq!(tesseract_confidence(-1, "text"), Some(0.0));
        assert_eq!(tesseract_confidence(0, " \n"), None);
    }

    #[test]
    fn mean_is_rounded() {
        assert_eq!(rounded_mean(&[]), None);
        assert_eq!(rounded_mean(&[0.5, 0.25]), Some(0.375));
        assert_eq!(rounded_mean(&[1.0, 0.486, 0.093]), Some(0.526));
    }
}
