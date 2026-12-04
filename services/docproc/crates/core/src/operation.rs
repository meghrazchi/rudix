//! The operations of the HTTP contract. A token is signed for exactly one of them.

use serde::{Deserialize, Serialize};

/// One `/v1/<operation>` endpoint.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum Operation {
    /// `POST /v1/extract`: text, blocks, and tables (R15-05).
    #[serde(rename = "extract")]
    Extract,
    /// `POST /v1/ocr`: rasterize and OCR pages (R15-04).
    #[serde(rename = "ocr")]
    Ocr,
    /// `POST /v1/chunk`: tokenization and chunking strategies (R15-06).
    #[serde(rename = "chunk")]
    Chunk,
    /// `POST /v1/normalize-scan`: normalization, language, and DLP in one pass (R15-06).
    #[serde(rename = "normalize-scan")]
    NormalizeScan,
}

impl Operation {
    /// Every operation, in route order.
    pub const ALL: [Operation; 4] = [
        Operation::Extract,
        Operation::Ocr,
        Operation::Chunk,
        Operation::NormalizeScan,
    ];

    /// The wire value (token claim `op`, metric label, path segment).
    pub fn as_str(self) -> &'static str {
        match self {
            Operation::Extract => "extract",
            Operation::Ocr => "ocr",
            Operation::Chunk => "chunk",
            Operation::NormalizeScan => "normalize-scan",
        }
    }

    /// The HTTP path of the operation.
    pub fn path(self) -> &'static str {
        match self {
            Operation::Extract => "/v1/extract",
            Operation::Ocr => "/v1/ocr",
            Operation::Chunk => "/v1/chunk",
            Operation::NormalizeScan => "/v1/normalize-scan",
        }
    }

    /// Parses a wire value; `None` for anything else.
    pub fn parse(value: &str) -> Option<Operation> {
        Operation::ALL.into_iter().find(|op| op.as_str() == value)
    }
}

impl std::fmt::Display for Operation {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.as_str())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trips_through_wire_values() {
        for op in Operation::ALL {
            assert_eq!(Operation::parse(op.as_str()), Some(op));
            assert_eq!(op.path(), format!("/v1/{}", op.as_str()));
            assert_eq!(op.to_string(), op.as_str());
            let json = serde_json::to_string(&op).unwrap_or_default();
            assert_eq!(json, format!("\"{}\"", op.as_str()));
            let back: Option<Operation> = serde_json::from_str(&json).ok();
            assert_eq!(back, Some(op));
        }
        assert_eq!(Operation::parse("OCR"), None);
        assert_eq!(Operation::parse(""), None);
    }
}
