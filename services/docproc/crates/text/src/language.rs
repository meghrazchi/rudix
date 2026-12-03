//! `detect_language_from_text` of
//! `backend/app/domains/documents/services/language_detection_service.py`: the density of
//! diagnostic characters in the first 4,000 characters, with the same float operations in
//! the same order and Python's `round(x, 3)`.

use serde::{Deserialize, Serialize};

use crate::pystr::python_strip;
use docproc_core::ocr::quality::round3;

const MIN_SAMPLE_LENGTH: usize = 20;
const SAMPLE_CHARS: usize = 4000;
const DE_SCALE: f64 = 8.0;
const ES_SCALE: f64 = 12.0;
const FR_SCALE: f64 = 5.0;

/// `LanguageDetectionResult` without the constant `source`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct LanguageResult {
    /// `en`, `de`, `es`, `fr`, or `None`.
    pub code: Option<String>,
    /// Rounded to three places; `0.0` without a language.
    pub confidence: f64,
}

impl LanguageResult {
    fn none() -> LanguageResult {
        LanguageResult {
            code: None,
            confidence: 0.0,
        }
    }

    fn found(code: &str, confidence: f64) -> LanguageResult {
        LanguageResult {
            code: Some(code.to_string()),
            confidence,
        }
    }
}

fn is_de(c: char) -> bool {
    "äöüÄÖÜß".contains(c)
}

fn is_es(c: char) -> bool {
    "ñÑ¿¡".contains(c)
}

fn is_fr(c: char) -> bool {
    "àâçéèêëîïôùûüœæÀÂÇÉÈÊËÎÏÔÙÛÜŒÆ".contains(c)
}

/// The detected language of `text` among `en`, `de`, `es`, `fr` (all supported, as the
/// ingestion stage calls it).
pub fn detect_language(text: &str) -> LanguageResult {
    let stripped = python_strip(text);
    if stripped.is_empty() {
        return LanguageResult::none();
    }
    let sample: Vec<char> = stripped.chars().take(SAMPLE_CHARS).collect();
    let length = sample.len();
    if length < MIN_SAMPLE_LENGTH {
        return LanguageResult::none();
    }
    let count = |test: fn(char) -> bool| sample.iter().filter(|&&c| test(c)).count() as f64;
    let total = length as f64;
    let de_density = count(is_de) / total * 100.0;
    let es_density = count(is_es) / total * 100.0;
    let fr_density = count(is_fr) / total * 100.0;
    if es_density > 0.0 {
        return LanguageResult::found("es", round3(f64::min(1.0, es_density * ES_SCALE / 100.0)));
    }
    if de_density > 0.0 {
        return LanguageResult::found("de", round3(f64::min(1.0, de_density * DE_SCALE / 100.0)));
    }
    if fr_density > 0.0 {
        return LanguageResult::found("fr", round3(f64::min(1.0, fr_density * FR_SCALE / 100.0)));
    }
    let ascii_ratio = count(|c| c.is_ascii()) / total;
    if ascii_ratio >= 0.92 {
        return LanguageResult::found("en", f64::min(1.0, round3(0.4 + ascii_ratio * 0.5)));
    }
    LanguageResult::none()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn detects_each_language() {
        let de = detect_language("Die Größe der Übung ist schön und gut, danke.");
        assert_eq!(de.code.as_deref(), Some("de"));
        let es = detect_language("¿Dónde está el niño? Mañana vamos al mercado.");
        assert_eq!(es.code.as_deref(), Some("es"));
        let fr = detect_language("Le café est très élégant à côté de la gare.");
        assert_eq!(fr.code.as_deref(), Some("fr"));
        let en = detect_language("The quick brown fox jumps over the lazy dog.");
        assert_eq!(en, LanguageResult::found("en", 0.9));
    }

    #[test]
    fn short_empty_and_unknown_text_has_no_language() {
        assert_eq!(detect_language("   "), LanguageResult::none());
        assert_eq!(detect_language("short"), LanguageResult::none());
        assert_eq!(
            detect_language("Это русский текст без латинских букв вообще."),
            LanguageResult::none()
        );
    }
}
