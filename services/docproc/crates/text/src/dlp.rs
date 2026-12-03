//! DLP finding counts of `scan_text_for_dlp`
//! (`backend/app/domains/documents/services/dlp_service.py`).
//!
//! The patterns come from `dlp_patterns.json`, generated from the Python definitions by
//! `backend/scripts/docproc_text_parity.py patterns` (a backend test fails when the file and
//! the Python patterns part). Python's negative lookaheads are *guards*: a match whose guarded
//! group start is followed by the guard pattern is rejected and the search restarts one
//! character after the rejected match's start, which is what Python's backtracking does for
//! a lookahead at a fixed offset (the generator refuses any other kind). Matching counts
//! non-overlapping matches, as `re.findall` does. Only counts leave this module; matched text
//! never does.
//!
//! Known difference, outside the corpus: in Unicode mode (`iban`) `\b` uses Rust's word
//! characters, which differ from Python's for combining marks, connector punctuation other
//! than `_`, and digits that are not decimal (for example `²`) next to a match.

use std::sync::LazyLock;

use regex::{Regex, RegexSet};
use serde::{Deserialize, Serialize};
use sha2::Digest;

use crate::pystr::char_len_at;

const PATTERNS_JSON: &str = include_str!("dlp_patterns.json");

#[derive(Debug, Deserialize)]
struct GuardSpec {
    group: usize,
    regex: String,
}

#[derive(Debug, Deserialize)]
struct PatternSpec {
    category: String,
    regex: String,
    guards: Vec<GuardSpec>,
}

#[derive(Debug, Deserialize)]
struct PatternFile {
    patterns: Vec<PatternSpec>,
    email_category: String,
    email_allowlist_domains: Vec<String>,
}

#[derive(Debug)]
struct Guard {
    group: usize,
    regex: Regex,
}

#[derive(Debug)]
struct Pattern {
    category: String,
    regex: Regex,
    guards: Vec<Guard>,
}

/// The compiled patterns. `None` only if the embedded file is broken, which the crate's tests
/// rule out; the scan then reports no findings and the operation refuses to run (see
/// [`available`]).
#[derive(Debug)]
struct Patterns {
    set: RegexSet,
    patterns: Vec<Pattern>,
    email_category: String,
    allowlist: Vec<String>,
}

fn compile(file: &str) -> Option<Patterns> {
    let spec: PatternFile = serde_json::from_str(file).ok()?;
    let mut patterns = Vec::with_capacity(spec.patterns.len());
    for pattern in &spec.patterns {
        let guards = pattern
            .guards
            .iter()
            .map(|guard| {
                Regex::new(&guard.regex).ok().map(|regex| Guard {
                    group: guard.group,
                    regex,
                })
            })
            .collect::<Option<Vec<_>>>()?;
        patterns.push(Pattern {
            category: pattern.category.clone(),
            regex: Regex::new(&pattern.regex).ok()?,
            guards,
        });
    }
    let set = RegexSet::new(spec.patterns.iter().map(|p| p.regex.as_str())).ok()?;
    Some(Patterns {
        set,
        patterns,
        email_category: spec.email_category,
        allowlist: spec
            .email_allowlist_domains
            .iter()
            .map(|domain| format!("@{domain}"))
            .collect(),
    })
}

static PATTERNS: LazyLock<Option<Patterns>> = LazyLock::new(|| compile(PATTERNS_JSON));

/// SHA-256 of the embedded pattern file (part of the scan options digest).
pub fn patterns_digest() -> String {
    docproc_core::ocr::options::hex(&sha2::Sha256::digest(PATTERNS_JSON.as_bytes()))
}

/// Whether the embedded patterns compiled (the service refuses DLP scans otherwise).
pub fn available() -> bool {
    PATTERNS.is_some()
}

/// One category with at least one finding (`DlpFinding`).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Finding {
    /// The category name of the Python definition.
    pub category: String,
    /// Matches counted.
    pub count: u64,
}

fn guards_pass(pattern: &Pattern, text: &str, captures: &regex::Captures<'_>) -> bool {
    pattern
        .guards
        .iter()
        .all(|guard| match captures.get(guard.group) {
            Some(group) => !guard.regex.is_match(&text[group.start()..]),
            None => true,
        })
}

fn allowed_email(allowlist: &[String], matched: &str) -> bool {
    let lower = matched.to_lowercase();
    allowlist.iter().any(|suffix| lower.ends_with(suffix))
}

fn count_pattern(patterns: &Patterns, pattern: &Pattern, text: &str) -> u64 {
    let is_email = pattern.category == patterns.email_category;
    let mut found = 0;
    let mut position = 0;
    while position <= text.len() {
        let Some(captures) = pattern.regex.captures_at(text, position) else {
            break;
        };
        let Some(whole) = captures.get(0) else {
            break;
        };
        if !guards_pass(pattern, text, &captures) {
            if whole.start() >= text.len() {
                break;
            }
            position = whole.start() + char_len_at(text, whole.start());
            continue;
        }
        if !(is_email && allowed_email(&patterns.allowlist, whole.as_str())) {
            found += 1;
        }
        position = if whole.end() > whole.start() {
            whole.end()
        } else {
            whole.end() + char_len_at(text, whole.end())
        };
    }
    found
}

/// Finding counts per category, in the order of the Python definitions; categories without
/// a finding are left out. Empty text has no findings (the Python scan skips it).
pub fn scan(text: &str) -> Vec<Finding> {
    let Some(patterns) = PATTERNS.as_ref() else {
        return Vec::new();
    };
    if text.is_empty() {
        return Vec::new();
    }
    let candidates = patterns.set.matches(text);
    patterns
        .patterns
        .iter()
        .enumerate()
        .filter(|(index, _)| candidates.matched(*index))
        .filter_map(|(_, pattern)| {
            let count = count_pattern(patterns, pattern, text);
            (count > 0).then(|| Finding {
                category: pattern.category.clone(),
                count,
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn counts(text: &str) -> Vec<(String, u64)> {
        scan(text)
            .into_iter()
            .map(|finding| (finding.category, finding.count))
            .collect()
    }

    #[test]
    fn the_embedded_patterns_compile() {
        assert!(available());
        assert!(compile("{}").is_none());
        assert!(compile(r#"{"patterns":[{"category":"x","regex":"(","guards":[]}],"email_category":"e","email_allowlist_domains":[]}"#).is_none());
        assert!(compile(r#"{"patterns":[{"category":"x","regex":"a","guards":[{"group":1,"regex":"("}]}],"email_category":"e","email_allowlist_domains":[]}"#).is_none());
    }

    #[test]
    fn counts_each_category() {
        let text = "SSN 123-45-6789, card 4111 1111 1111 1111, mail jane@corp.io, \
                    call 555-123-4567, IBAN DE89370400440532013000.";
        assert_eq!(
            counts(text),
            vec![
                ("ssn".to_string(), 1),
                ("credit_card".to_string(), 1),
                ("email_address".to_string(), 1),
                ("phone_number".to_string(), 1),
                ("iban".to_string(), 1),
            ]
        );
    }

    #[test]
    fn guards_reject_like_python_lookaheads() {
        for text in [
            "000-12-3456",
            "666-12-3456",
            "912-12-3456",
            "123-00-4567",
            "123-45-0000",
        ] {
            assert!(counts(text).iter().all(|(c, _)| c != "ssn"), "{text}");
        }
        assert_eq!(counts("a 123 45 6789 b"), vec![("ssn".to_string(), 1)]);
    }

    #[test]
    fn allowlisted_emails_are_not_counted() {
        assert_eq!(counts("a@example.com b@TEST.com"), vec![]);
        assert_eq!(
            counts("x@example.com y@corp.de"),
            vec![("email_address".to_string(), 1)]
        );
    }

    #[test]
    fn the_patterns_digest_is_stable() {
        assert_eq!(patterns_digest(), patterns_digest());
        assert_eq!(patterns_digest().len(), 64);
    }

    #[test]
    fn empty_text_has_no_findings() {
        assert!(scan("").is_empty());
        assert!(scan("nothing sensitive here").is_empty());
    }
}
