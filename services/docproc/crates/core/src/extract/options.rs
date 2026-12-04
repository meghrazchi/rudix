//! The options of `POST /v1/extract` and their validation.
//!
//! The backend (`backend/app/workers/ingestion/stages/extract.py`) sends:
//! `{"max_pages": 500, "tables": true, "images": true, "min_chars_per_page": 30,
//! "result_key": "<prefix>/docproc/<version>/pdf-rust.json"}`; `whitespace_tables` is
//! optional. Unknown options are refused; errors name the option, never its value.

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use super::page::PageOptions;
use crate::ocr::options::hex;
use crate::Limits;

/// Highest `min_chars_per_page` accepted (the backend setting allows up to 1000).
pub const MAX_MIN_CHARS: u64 = 100_000;

/// The `/v1/extract` option that failed validation. `field()` is safe to return.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ExtractOptionError {
    /// An option the operation does not know.
    Unknown,
    /// `max_pages` is not a positive integer.
    MaxPages,
    /// `tables` is not a boolean.
    Tables,
    /// `images` is not a boolean.
    Images,
    /// `whitespace_tables` is not a boolean.
    WhitespaceTables,
    /// `min_chars_per_page` is not an integer from 0 to [`MAX_MIN_CHARS`].
    MinChars,
    /// `result_key` is missing, or not a `.json` object under `<prefix>/docproc/`.
    ResultKey,
}

impl ExtractOptionError {
    /// The option name, prefixed with `options.`.
    pub fn field(self) -> &'static str {
        match self {
            ExtractOptionError::Unknown => "options",
            ExtractOptionError::MaxPages => "options.max_pages",
            ExtractOptionError::Tables => "options.tables",
            ExtractOptionError::Images => "options.images",
            ExtractOptionError::WhitespaceTables => "options.whitespace_tables",
            ExtractOptionError::MinChars => "options.min_chars_per_page",
            ExtractOptionError::ResultKey => "options.result_key",
        }
    }
}

/// Validated extraction options, with the service limits applied.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ExtractOptions {
    /// The page limit the backend asked for (`PDF_EXTRACTION_MAX_PAGES`).
    pub requested_max_pages: u32,
    /// The effective limit: the smaller of the request and `DOCPROC_MAX_PAGES`.
    pub max_pages: u32,
    /// What each page extracts.
    pub page: PageOptions,
    /// The object the result is written to.
    pub result_key: String,
}

const KNOWN: [&str; 6] = [
    "max_pages",
    "tables",
    "images",
    "whitespace_tables",
    "min_chars_per_page",
    "result_key",
];

fn flag(
    options: &Map<String, Value>,
    name: &str,
    error: ExtractOptionError,
) -> Result<bool, ExtractOptionError> {
    match options.get(name) {
        None => Ok(name != "whitespace_tables"),
        Some(value) => value.as_bool().ok_or(error),
    }
}

/// Checks `result_key` sits below `<prefix>/docproc/` and is a `.json` object.
pub fn parse_result_key(value: Option<&Value>, prefix: &str) -> Option<String> {
    let key = value.and_then(Value::as_str)?;
    let below = key.strip_prefix(&format!("{prefix}/docproc/"))?;
    (!below.is_empty() && key.ends_with(".json")).then(|| key.to_string())
}

impl ExtractOptions {
    /// Validates `options` against the service limits.
    pub fn parse(
        options: &Map<String, Value>,
        limits: &Limits,
        prefix: &str,
    ) -> Result<ExtractOptions, ExtractOptionError> {
        if options.keys().any(|key| !KNOWN.contains(&key.as_str())) {
            return Err(ExtractOptionError::Unknown);
        }
        let requested_max_pages = match options.get("max_pages") {
            None => limits.max_pages,
            Some(value) => value
                .as_u64()
                .filter(|pages| *pages > 0)
                .map(|pages| u32::try_from(pages).unwrap_or(u32::MAX))
                .ok_or(ExtractOptionError::MaxPages)?,
        };
        let min_chars_per_page = match options.get("min_chars_per_page") {
            None => 30,
            Some(value) => value
                .as_u64()
                .filter(|chars| *chars <= MAX_MIN_CHARS)
                .ok_or(ExtractOptionError::MinChars)?,
        };
        let page = PageOptions {
            min_chars_per_page,
            tables: flag(options, "tables", ExtractOptionError::Tables)?,
            images: flag(options, "images", ExtractOptionError::Images)?,
            whitespace_tables: flag(
                options,
                "whitespace_tables",
                ExtractOptionError::WhitespaceTables,
            )?,
        };
        let result_key = parse_result_key(options.get("result_key"), prefix)
            .ok_or(ExtractOptionError::ResultKey)?;
        Ok(ExtractOptions {
            requested_max_pages,
            max_pages: requested_max_pages.min(limits.max_pages),
            page,
            result_key,
        })
    }

    /// A short digest of everything that changes the result (not the result key).
    pub fn digest(&self) -> String {
        let canonical = format!(
            "extract-v1;requested_max_pages={};max_pages={};min_chars={};tables={};images={};whitespace_tables={}",
            self.requested_max_pages,
            self.max_pages,
            self.page.min_chars_per_page,
            self.page.tables,
            self.page.images,
            self.page.whitespace_tables,
        );
        hex(&Sha256::digest(canonical.as_bytes()))[..16].to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const PREFIX: &str = "uploads/org/user/doc";

    fn parse(value: Value) -> Result<ExtractOptions, ExtractOptionError> {
        let limits = Limits {
            max_pages: 100,
            ..Limits::default()
        };
        ExtractOptions::parse(value.as_object().unwrap_or(&Map::new()), &limits, PREFIX)
    }

    fn key() -> Value {
        json!(format!("{PREFIX}/docproc/base/pdf-rust.json"))
    }

    #[test]
    fn defaults_and_limits() {
        let options = parse(json!({"result_key": key()})).unwrap_or_else(|_| unreachable!());
        assert_eq!((options.requested_max_pages, options.max_pages), (100, 100));
        assert!(options.page.tables && options.page.images && !options.page.whitespace_tables);
        assert_eq!(options.page.min_chars_per_page, 30);
        let capped = parse(
            json!({"result_key": key(), "max_pages": 500, "tables": false,
            "images": false, "whitespace_tables": true, "min_chars_per_page": 0}),
        )
        .unwrap_or_else(|_| unreachable!());
        assert_eq!((capped.requested_max_pages, capped.max_pages), (500, 100));
        assert!(!capped.page.tables && !capped.page.images && capped.page.whitespace_tables);
        assert_ne!(options.digest(), capped.digest());
        assert_eq!(options.digest().len(), 16);
        let huge = parse(json!({"result_key": key(), "max_pages": u64::MAX}))
            .unwrap_or_else(|_| unreachable!());
        assert_eq!(huge.requested_max_pages, u32::MAX);
    }

    #[test]
    fn invalid_options_name_the_field() {
        let cases = [
            (json!({"result_key": key(), "x": 1}), "options"),
            (
                json!({"result_key": key(), "max_pages": 0}),
                "options.max_pages",
            ),
            (
                json!({"result_key": key(), "max_pages": "5"}),
                "options.max_pages",
            ),
            (json!({"result_key": key(), "tables": 1}), "options.tables"),
            (
                json!({"result_key": key(), "images": "yes"}),
                "options.images",
            ),
            (
                json!({"result_key": key(), "whitespace_tables": null}),
                "options.whitespace_tables",
            ),
            (
                json!({"result_key": key(), "min_chars_per_page": -1}),
                "options.min_chars_per_page",
            ),
            (
                json!({"result_key": key(), "min_chars_per_page": 100_001}),
                "options.min_chars_per_page",
            ),
            (json!({}), "options.result_key"),
            (
                json!({"result_key": "uploads/other/docproc/x.json"}),
                "options.result_key",
            ),
            (
                json!({"result_key": format!("{PREFIX}/docproc/x.txt")}),
                "options.result_key",
            ),
            (
                json!({"result_key": format!("{PREFIX}/docproc/")}),
                "options.result_key",
            ),
        ];
        for (value, field) in cases {
            assert_eq!(
                parse(value).err().map(ExtractOptionError::field),
                Some(field)
            );
        }
    }
}
