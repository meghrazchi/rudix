//! `POST /v1/normalize-scan`: cleaning, then language detection and DLP over the cleaned
//! text, joined as the `clean_detect` and `dlp` stages join it (`"\n"` between non-empty
//! pages).

use serde::{Deserialize, Serialize};

use crate::dlp::{self, Finding};
use crate::document::InputPage;
use crate::language::{detect_language, LanguageResult};
use crate::normalize::{clean_sections, CleanedPage, CleaningStats};

/// What the scan computes besides cleaning.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ScanOptions {
    /// Detect the language.
    pub language: bool,
    /// Count DLP findings.
    pub dlp: bool,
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
