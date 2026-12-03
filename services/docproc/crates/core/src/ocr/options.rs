//! The options of `POST /v1/ocr` and their validation.
//!
//! The backend (`backend/app/workers/ingestion/stages/ocr.py`) sends:
//! `{"pages": [1, 3], "languages": "eng+deu", "dpi": 300, "max_pages": 100,
//! "page_timeout_ms": 60000, "result_key": "<prefix>/docproc/<version>/ocr-rust.json"}`.
//! Unknown options are refused; errors name the option, never its value.

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use crate::Limits;

/// Most candidate pages one request may list (the body limit bounds it too).
pub const MAX_LISTED_PAGES: usize = 10_000;
/// Highest page number accepted.
pub const MAX_PAGE_NUMBER: u64 = 100_000;
/// Most languages in one request.
pub const MAX_LANGUAGES: usize = 8;
/// Lowest and highest rasterization resolution.
pub const DPI_RANGE: (u32, u32) = (72, 600);
/// Default resolution (the Python path's `OCR_IMAGE_DPI` default).
pub const DEFAULT_DPI: u32 = 300;

/// The `/v1/ocr` option that failed validation. `field()` is safe to return to the caller.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OcrOptionError {
    /// An option the operation does not know.
    Unknown,
    /// `pages` is missing, not a list of page numbers, or too long.
    Pages,
    /// `languages` is missing, malformed, or names a language that is not installed.
    Languages,
    /// `dpi` is not an integer in [`DPI_RANGE`].
    Dpi,
    /// `max_pages` is not a positive integer.
    MaxPages,
    /// `page_timeout_ms` is not a positive integer.
    PageTimeout,
    /// `result_key` is missing, or not a `.json` object under `<prefix>/docproc/`.
    ResultKey,
}

impl OcrOptionError {
    /// The option name, prefixed with `options.`.
    pub fn field(self) -> &'static str {
        match self {
            OcrOptionError::Unknown => "options",
            OcrOptionError::Pages => "options.pages",
            OcrOptionError::Languages => "options.languages",
            OcrOptionError::Dpi => "options.dpi",
            OcrOptionError::MaxPages => "options.max_pages",
            OcrOptionError::PageTimeout => "options.page_timeout_ms",
            OcrOptionError::ResultKey => "options.result_key",
        }
    }
}

/// Validated OCR options, with the service limits already applied.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OcrOptions {
    /// The candidate pages (1-based) as sent, before the page limit.
    pub requested_pages: Vec<u32>,
    /// The pages to OCR: `requested_pages` cut to `max_pages`, in request order (as Python).
    pub pages: Vec<u32>,
    /// Tesseract language codes, in request order, without duplicates.
    pub languages: Vec<String>,
    /// Rasterization resolution.
    pub dpi: u32,
    /// The effective page limit: the smaller of the option and `DOCPROC_MAX_PAGES`.
    pub max_pages: u32,
    /// The effective per-page budget: the smaller of the option and `DOCPROC_PAGE_TIMEOUT_MS`.
    pub page_timeout_ms: u64,
    /// The object the result is written to.
    pub result_key: String,
}

const KNOWN: [&str; 6] = [
    "pages",
    "languages",
    "dpi",
    "max_pages",
    "page_timeout_ms",
    "result_key",
];

fn valid_language_code(code: &str) -> bool {
    // Tesseract traineddata names: `eng`, `chi_sim`, `aze_cyrl`.
    let mut parts = code.splitn(2, '_');
    let base = parts.next().unwrap_or_default();
    let script_ok = parts
        .next()
        .is_none_or(|s| (2..=8).contains(&s.len()) && s.chars().all(|c| c.is_ascii_lowercase()));
    base.len() == 3 && base.chars().all(|c| c.is_ascii_lowercase()) && script_ok
}

/// Splits a Tesseract language string the way the Python path does (`+` and `,`), drops
/// empty entries and duplicates, and checks each code against `installed`.
pub fn parse_languages(value: &str, installed: &[String]) -> Result<Vec<String>, OcrOptionError> {
    let mut languages: Vec<String> = Vec::new();
    for code in value.split(['+', ',']).map(str::trim) {
        if code.is_empty() {
            continue;
        }
        if !valid_language_code(code) || !installed.iter().any(|known| known == code) {
            return Err(OcrOptionError::Languages);
        }
        if !languages.iter().any(|seen| seen == code) {
            languages.push(code.to_string());
        }
    }
    if languages.is_empty() || languages.len() > MAX_LANGUAGES {
        return Err(OcrOptionError::Languages);
    }
    Ok(languages)
}

/// Parses a comma-separated list of installed language codes (`DOCPROC_OCR_LANGUAGES`).
/// `None` when the list is empty or a code is malformed.
pub fn parse_installed_languages(value: &str) -> Option<Vec<String>> {
    let mut codes: Vec<String> = Vec::new();
    for code in value.split(',').map(str::trim).filter(|c| !c.is_empty()) {
        if !valid_language_code(code) {
            return None;
        }
        if !codes.iter().any(|seen| seen == code) {
            codes.push(code.to_string());
        }
    }
    (!codes.is_empty()).then_some(codes)
}

fn positive(value: Option<&Value>, error: OcrOptionError) -> Result<Option<u64>, OcrOptionError> {
    match value {
        None => Ok(None),
        Some(value) => match value.as_u64() {
            Some(number) if number > 0 => Ok(Some(number)),
            _ => Err(error),
        },
    }
}

fn parse_pages(value: Option<&Value>) -> Result<Vec<u32>, OcrOptionError> {
    let list = value
        .and_then(Value::as_array)
        .ok_or(OcrOptionError::Pages)?;
    if list.len() > MAX_LISTED_PAGES {
        return Err(OcrOptionError::Pages);
    }
    list.iter()
        .map(|page| match page.as_u64() {
            Some(number) if (1..=MAX_PAGE_NUMBER).contains(&number) => {
                u32::try_from(number).map_err(|_| OcrOptionError::Pages)
            }
            _ => Err(OcrOptionError::Pages),
        })
        .collect()
}

fn parse_result_key(value: Option<&Value>, prefix: &str) -> Result<String, OcrOptionError> {
    let key = value
        .and_then(Value::as_str)
        .ok_or(OcrOptionError::ResultKey)?;
    // Results go below `<prefix>/docproc/` only, so a result can never overwrite the
    // uploaded object (which the extension boundary of the prefix also covers).
    let folder = format!("{prefix}/docproc/");
    let below = key.strip_prefix(&folder).unwrap_or_default();
    if below.is_empty() || !key.ends_with(".json") {
        return Err(OcrOptionError::ResultKey);
    }
    Ok(key.to_string())
}

impl OcrOptions {
    /// Validates `options` against the service limits and the installed languages. The
    /// caller checks `result_key` against the signed prefix as well (storage scope).
    pub fn parse(
        options: &Map<String, Value>,
        limits: &Limits,
        installed: &[String],
        prefix: &str,
    ) -> Result<OcrOptions, OcrOptionError> {
        if options.keys().any(|key| !KNOWN.contains(&key.as_str())) {
            return Err(OcrOptionError::Unknown);
        }
        let requested_pages = parse_pages(options.get("pages"))?;
        let languages = options
            .get("languages")
            .and_then(Value::as_str)
            .ok_or(OcrOptionError::Languages)
            .and_then(|value| parse_languages(value, installed))?;
        let dpi = match options.get("dpi") {
            None => DEFAULT_DPI,
            Some(value) => value
                .as_u64()
                .and_then(|dpi| u32::try_from(dpi).ok())
                .filter(|dpi| (DPI_RANGE.0..=DPI_RANGE.1).contains(dpi))
                .ok_or(OcrOptionError::Dpi)?,
        };
        let max_pages = positive(options.get("max_pages"), OcrOptionError::MaxPages)?.map_or(
            limits.max_pages,
            |value| {
                u32::try_from(value)
                    .unwrap_or(u32::MAX)
                    .min(limits.max_pages)
            },
        );
        let page_timeout_ms =
            positive(options.get("page_timeout_ms"), OcrOptionError::PageTimeout)?
                .map_or(limits.page_timeout_ms, |value| {
                    value.min(limits.page_timeout_ms)
                });
        let result_key = parse_result_key(options.get("result_key"), prefix)?;
        let pages = requested_pages
            .iter()
            .copied()
            .take(max_pages as usize)
            .collect();
        Ok(OcrOptions {
            requested_pages,
            pages,
            languages,
            dpi,
            max_pages,
            page_timeout_ms,
            result_key,
        })
    }

    /// The `+`-joined language string Tesseract is initialised with.
    pub fn tesseract_languages(&self) -> String {
        self.languages.join("+")
    }

    /// A short digest of everything that changes the result (not the result key), so a
    /// stored result is reused only for the same request.
    pub fn digest(&self) -> String {
        let pages: Vec<String> = self.pages.iter().map(u32::to_string).collect();
        let canonical = format!(
            "ocr-v1;pages={};languages={};dpi={};page_timeout_ms={}",
            pages.join(","),
            self.tesseract_languages(),
            self.dpi,
            self.page_timeout_ms
        );
        let digest = Sha256::digest(canonical.as_bytes());
        hex(&digest)[..16].to_string()
    }
}

/// Lowercase hexadecimal of `bytes`.
pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// The pixel size of a page of `width_pt` x `height_pt` points rendered at `dpi`, rounded
/// up the way MuPDF sizes its pixmaps (a tolerance absorbs float noise).
pub fn raster_size(width_pt: f32, height_pt: f32, dpi: u32) -> (u32, u32) {
    let scale = f64::from(dpi) / 72.0;
    let side = |points: f32| -> u32 {
        let pixels = (f64::from(points.abs()) * scale - 0.001).ceil();
        if pixels.is_finite() && pixels >= 1.0 {
            // Saturating: an absurd page size is caught by the pixel limit.
            pixels.min(f64::from(u32::MAX)) as u32
        } else {
            1
        }
    };
    (side(width_pt), side(height_pt))
}

#[cfg(test)]
#[path = "options_tests.rs"]
mod tests;
