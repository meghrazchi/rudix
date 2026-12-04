//! `POST /v1/normalize-scan`: cleaning, then language detection and DLP over the cleaned
//! text, joined as the `clean_detect` and `dlp` stages join it (`"\n"` between non-empty
//! pages).

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use crate::dlp::{self, Finding};
use crate::document::InputPage;
use crate::language::{detect_language, LanguageResult};
use crate::normalize::{clean_sections, CleanedPage, CleaningStats};
use docproc_core::extract::options::parse_result_key;
use docproc_core::ocr::options::hex;

/// What the scan computes besides cleaning.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ScanOptions {
    /// Detect the language.
    pub language: bool,
    /// Count DLP findings.
    pub dlp: bool,
}

/// The `/v1/normalize-scan` option that failed validation. `field()` is safe to return.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ScanOptionError {
    /// An option the operation does not know.
    Unknown,
    /// `language` is not a boolean.
    Language,
    /// `dlp` is not a boolean.
    Dlp,
    /// `result_key` is missing, or not a `.json` object under `<prefix>/docproc/`.
    ResultKey,
}

impl ScanOptionError {
    /// The option name, prefixed with `options.`.
    pub fn field(self) -> &'static str {
        match self {
            ScanOptionError::Unknown => "options",
            ScanOptionError::Language => "options.language",
            ScanOptionError::Dlp => "options.dlp",
            ScanOptionError::ResultKey => "options.result_key",
        }
    }
}

/// Version of the normalize/scan output semantics in the reuse digest; bump when it changes.
pub const SCAN_DIGEST_TAG: &str = "normalize-scan-v1";

const KNOWN: [&str; 3] = ["language", "dlp", "result_key"];

fn flag(
    options: &Map<String, Value>,
    name: &str,
    error: ScanOptionError,
) -> Result<bool, ScanOptionError> {
    options
        .get(name)
        .map_or(Ok(true), |value| value.as_bool().ok_or(error))
}

impl ScanOptions {
    /// Validates `options` (`{"language": true, "dlp": true, "result_key": "..."}`; both
    /// steps default to on); returns the options and the result key.
    pub fn parse(
        options: &Map<String, Value>,
        prefix: &str,
    ) -> Result<(ScanOptions, String), ScanOptionError> {
        if options.keys().any(|key| !KNOWN.contains(&key.as_str())) {
            return Err(ScanOptionError::Unknown);
        }
        let parsed = ScanOptions {
            language: flag(options, "language", ScanOptionError::Language)?,
            dlp: flag(options, "dlp", ScanOptionError::Dlp)?,
        };
        let key = parse_result_key(options.get("result_key"), prefix)
            .ok_or(ScanOptionError::ResultKey)?;
        Ok((parsed, key))
    }

    /// What decides the output, for the stored result's reuse check: the steps and the DLP
    /// pattern set, so a regenerated pattern file never reuses an older result. The
    /// `normalize-scan-v1` tag names the normalization and language-detection semantics:
    /// bump it whenever their output changes for the same options and input.
    pub fn digest(&self) -> String {
        let canonical = format!(
            "{SCAN_DIGEST_TAG};{}|{}|{}",
            self.language,
            self.dlp,
            dlp::patterns_digest()
        );
        hex(&Sha256::digest(canonical.as_bytes()))
    }
}

/// DLP counts of the joined text (`DlpScanResult` before the policy is applied).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct DlpCounts {
    /// Categories with findings, in definition order.
    pub findings: Vec<Finding>,
    /// Sum of the counts.
    pub total_findings: u64,
    /// The joined text was empty (the Python scan reports `skipped`).
    pub skipped: bool,
}

/// The scan of one document.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ScanResult {
    /// Cleaned pages, in input order.
    pub pages: Vec<CleanedPage>,
    /// Summed cleaning statistics.
    pub stats: CleaningStats,
    /// The detected language, when asked for.
    pub language: Option<LanguageResult>,
    /// DLP counts, when asked for.
    pub dlp: Option<DlpCounts>,
}

/// The joined cleaned text the language and DLP steps read.
pub fn joined_text(pages: &[CleanedPage]) -> String {
    pages
        .iter()
        .filter(|page| !page.text.is_empty())
        .map(|page| page.text.as_str())
        .collect::<Vec<_>>()
        .join("\n")
}

/// Cleans `pages` and scans the result.
pub fn normalize_scan(pages: &[InputPage], options: ScanOptions) -> ScanResult {
    let (cleaned, stats) = clean_sections(pages);
    let joined = (options.language || options.dlp).then(|| joined_text(&cleaned));
    let text = joined.as_deref().unwrap_or("");
    let language = options.language.then(|| detect_language(text));
    let dlp = options.dlp.then(|| {
        let findings = dlp::scan(text);
        DlpCounts {
            total_findings: findings.iter().map(|f| f.count).sum(),
            findings,
            skipped: text.is_empty(),
        }
    });
    ScanResult {
        pages: cleaned,
        stats,
        language,
        dlp,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn page(number: i64, text: &str) -> InputPage {
        InputPage {
            page_number: number,
            text: text.to_string(),
        }
    }

    #[test]
    fn scans_the_joined_cleaned_text() {
        let pages = [
            page(1, "Call  555-123-4567 today and tomorrow."),
            page(2, "\u{0}"),
            page(3, "jane@corp.io"),
        ];
        let result = normalize_scan(
            &pages,
            ScanOptions {
                language: true,
                dlp: true,
            },
        );
        assert_eq!(result.pages[1].text, "");
        assert_eq!(
            joined_text(&result.pages),
            "Call 555-123-4567 today and tomorrow.\njane@corp.io"
        );
        assert_eq!(result.language.and_then(|l| l.code).as_deref(), Some("en"));
        let dlp = result.dlp.unwrap_or(DlpCounts {
            findings: vec![],
            total_findings: 0,
            skipped: true,
        });
        assert_eq!(dlp.total_findings, 2);
        assert!(!dlp.skipped);
    }

    #[test]
    fn parses_scan_options() {
        let prefix = "uploads/o/u/d";
        let key = format!("{prefix}/docproc/base/clean-rust.json");
        let mut options = Map::new();
        options.insert("result_key".to_string(), Value::from(key.clone()));
        let parsed = ScanOptions::parse(&options, prefix);
        let on = ScanOptions {
            language: true,
            dlp: true,
        };
        assert_eq!(parsed, Ok((on, key)));
        options.insert("dlp".to_string(), Value::from(false));
        let off = ScanOptions::parse(&options, prefix).map(|(o, _)| o);
        assert_eq!(off.map(|o| o.dlp), Ok(false));
        assert_ne!(on.digest(), off.map(|o| o.digest()).unwrap_or_default());
        let canonical = format!("normalize-scan-v1;true|true|{}", dlp::patterns_digest());
        assert_eq!(on.digest(), hex(&Sha256::digest(canonical.as_bytes())));
        for (name, value, error) in [
            ("dlp", Value::from(1), ScanOptionError::Dlp),
            ("language", Value::from("yes"), ScanOptionError::Language),
            ("extra", Value::from(1), ScanOptionError::Unknown),
            (
                "result_key",
                Value::from("x.json"),
                ScanOptionError::ResultKey,
            ),
        ] {
            let mut bad = options.clone();
            bad.insert(name.to_string(), value);
            assert_eq!(ScanOptions::parse(&bad, prefix), Err(error));
            assert!(error.field().starts_with("options"));
        }
    }

    #[test]
    fn options_switch_steps_off_and_empty_text_is_skipped() {
        let off = normalize_scan(
            &[page(1, "x")],
            ScanOptions {
                language: false,
                dlp: false,
            },
        );
        assert_eq!((off.language, off.dlp), (None, None));
        let empty = normalize_scan(
            &[page(1, "  ")],
            ScanOptions {
                language: false,
                dlp: true,
            },
        );
        assert_eq!(
            empty.dlp,
            Some(DlpCounts {
                findings: vec![],
                total_findings: 0,
                skipped: true
            })
        );
    }
}
