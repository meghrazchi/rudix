//! The options of `POST /v1/chunk` and their validation.
//!
//! The backend (`backend/app/workers/ingestion/docproc_text.py`) sends the resolved values
//! of its `ChunkingService`: `{"strategy": "token_recursive", "chunk_size_tokens": 700,
//! "chunk_overlap_tokens": 120, "min_tokens": 32, "encoding": "cl100k_base",
//! "result_key": "<prefix>/docproc/<version>/chunk-rust.json"}`. Unknown options are
//! refused; errors name the option, never its value.

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use super::Strategy;
use crate::tokenizer::Tokenizer;
use docproc_core::extract::options::parse_result_key;
use docproc_core::ocr::options::hex;

/// The largest chunk size accepted (the API profile allows up to 4,000).
pub const MAX_CHUNK_TOKENS: u64 = 100_000;

/// Version of the chunk output semantics in the reuse digest; bump when the output changes.
pub const CHUNK_DIGEST_TAG: &str = "chunk-v1";

/// The `/v1/chunk` option that failed validation. `field()` is safe to return.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ChunkOptionError {
    /// An option the operation does not know.
    Unknown,
    /// `strategy` is missing or not one this service runs.
    Strategy,
    /// `chunk_size_tokens` is not an integer from 1 to [`MAX_CHUNK_TOKENS`].
    ChunkSize,
    /// `chunk_overlap_tokens` is not an integer below `chunk_size_tokens`.
    Overlap,
    /// `min_tokens` is not a positive integer.
    MinTokens,
    /// `encoding` is not an encoding this build carries.
    Encoding,
    /// `result_key` is missing, or not a `.json` object under `<prefix>/docproc/`.
    ResultKey,
}

impl ChunkOptionError {
    /// The option name, prefixed with `options.`.
    pub fn field(self) -> &'static str {
        match self {
            ChunkOptionError::Unknown => "options",
            ChunkOptionError::Strategy => "options.strategy",
            ChunkOptionError::ChunkSize => "options.chunk_size_tokens",
            ChunkOptionError::Overlap => "options.chunk_overlap_tokens",
            ChunkOptionError::MinTokens => "options.min_tokens",
            ChunkOptionError::Encoding => "options.encoding",
            ChunkOptionError::ResultKey => "options.result_key",
        }
    }
}

/// Validated chunking options.
#[derive(Clone, Copy, Debug)]
pub struct ChunkOptions {
    /// The strategy.
    pub strategy: Strategy,
    /// Tokens per chunk.
    pub chunk_size: usize,
    /// Tokens shared by neighbouring windows.
    pub overlap: usize,
    /// The smallest last window kept (`tiny_chunk_min_tokens`).
    pub min_tokens: usize,
    /// The encoding.
    pub tokenizer: Tokenizer,
}

impl ChunkOptions {
    /// Options without a request (tests, the parity example).
    pub fn new(
        strategy: Strategy,
        chunk_size: usize,
        overlap: usize,
        min_tokens: usize,
        tokenizer: Tokenizer,
    ) -> ChunkOptions {
        ChunkOptions {
            strategy,
            chunk_size,
            overlap,
            min_tokens,
            tokenizer,
        }
    }

    /// `chunk_size - overlap` (validation keeps it positive).
    pub fn stride(&self) -> usize {
        self.chunk_size.saturating_sub(self.overlap).max(1)
    }

    /// What decides the output, for the stored result's reuse check. The `chunk-v1` tag
    /// names the output semantics: bump it whenever chunking output changes for the same
    /// options and input, so a retry after an upgrade never reuses an older stored result.
    pub fn digest(&self) -> String {
        let canonical = format!(
            "{CHUNK_DIGEST_TAG};{}|{}|{}|{}|{}",
            self.strategy.as_str(),
            self.chunk_size,
            self.overlap,
            self.min_tokens,
            self.tokenizer.name()
        );
        hex(&Sha256::digest(canonical.as_bytes()))
    }
}

const KNOWN: [&str; 6] = [
    "strategy",
    "chunk_size_tokens",
    "chunk_overlap_tokens",
    "min_tokens",
    "encoding",
    "result_key",
];

fn integer(value: Option<&Value>) -> Option<usize> {
    value
        .and_then(Value::as_u64)
        .and_then(|n| usize::try_from(n).ok())
}

/// Validates `options`; returns the chunking options and the result key.
pub fn parse(
    options: &Map<String, Value>,
    prefix: &str,
) -> Result<(ChunkOptions, String), ChunkOptionError> {
    if options.keys().any(|key| !KNOWN.contains(&key.as_str())) {
        return Err(ChunkOptionError::Unknown);
    }
    let strategy = options
        .get("strategy")
        .and_then(Value::as_str)
        .and_then(Strategy::parse)
        .ok_or(ChunkOptionError::Strategy)?;
    let chunk_size = integer(options.get("chunk_size_tokens"))
        .filter(|size| (1..=MAX_CHUNK_TOKENS as usize).contains(size))
        .ok_or(ChunkOptionError::ChunkSize)?;
    let overlap = integer(options.get("chunk_overlap_tokens"))
        .filter(|overlap| *overlap < chunk_size)
        .ok_or(ChunkOptionError::Overlap)?;
    let min_tokens = integer(options.get("min_tokens"))
        .filter(|min| *min >= 1)
        .ok_or(ChunkOptionError::MinTokens)?;
    let tokenizer = options
        .get("encoding")
        .and_then(Value::as_str)
        .and_then(Tokenizer::named)
        .ok_or(ChunkOptionError::Encoding)?;
    let result_key =
        parse_result_key(options.get("result_key"), prefix).ok_or(ChunkOptionError::ResultKey)?;
    Ok((
        ChunkOptions::new(strategy, chunk_size, overlap, min_tokens, tokenizer),
        result_key,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const PREFIX: &str = "uploads/org/user/doc";

    fn valid() -> Map<String, Value> {
        let value = json!({
            "strategy": "heading_aware",
            "chunk_size_tokens": 700,
            "chunk_overlap_tokens": 120,
            "min_tokens": 32,
            "encoding": "cl100k_base",
            "result_key": format!("{PREFIX}/docproc/base/chunk-rust.json"),
        });
        value.as_object().cloned().unwrap_or_default()
    }

    #[test]
    fn parses_valid_options() {
        let parsed = parse(&valid(), PREFIX);
        assert!(parsed.is_ok());
        let Ok((options, key)) = parsed else { return };
        assert_eq!(options.strategy, Strategy::HeadingAware);
        assert_eq!(
            (options.chunk_size, options.overlap, options.min_tokens),
            (700, 120, 32)
        );
        assert_eq!(options.stride(), 580);
        assert_eq!(key, format!("{PREFIX}/docproc/base/chunk-rust.json"));
        assert_eq!(options.digest().len(), 64);
    }

    #[test]
    fn digest_carries_the_output_version_tag() {
        let parsed = parse(&valid(), PREFIX);
        assert!(parsed.is_ok());
        let Ok((options, _)) = parsed else { return };
        let canonical = format!(
            "chunk-v1;{}|700|120|32|{}",
            options.strategy.as_str(),
            options.tokenizer.name()
        );
        assert_eq!(options.digest(), hex(&Sha256::digest(canonical.as_bytes())));
    }

    #[test]
    fn names_the_failing_option() {
        let cases: [(&str, Value, ChunkOptionError); 9] = [
            ("extra", json!(1), ChunkOptionError::Unknown),
            (
                "strategy",
                json!("hierarchical"),
                ChunkOptionError::Strategy,
            ),
            ("chunk_size_tokens", json!(0), ChunkOptionError::ChunkSize),
            (
                "chunk_size_tokens",
                json!(200_000),
                ChunkOptionError::ChunkSize,
            ),
            (
                "chunk_overlap_tokens",
                json!(700),
                ChunkOptionError::Overlap,
            ),
            ("min_tokens", json!(0), ChunkOptionError::MinTokens),
            ("encoding", json!("gpt2"), ChunkOptionError::Encoding),
            (
                "result_key",
                json!("uploads/org/user/doc.pdf"),
                ChunkOptionError::ResultKey,
            ),
            ("chunk_overlap_tokens", json!(-1), ChunkOptionError::Overlap),
        ];
        for (name, value, error) in cases {
            let mut options = valid();
            options.insert(name.to_string(), value);
            assert_eq!(parse(&options, PREFIX).err(), Some(error), "{name}");
            assert!(error.field().starts_with("options"));
        }
    }
}
