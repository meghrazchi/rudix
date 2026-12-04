//! The staged input of the text operations.
//!
//! The worker writes the pages it would hand to the Python path as one JSON object below
//! `<prefix>/docproc/` (`{"version": 1, "pages": [{"page_number": 1, "text": "..."}]}`) and
//! names it as the request's `object_key`. Unknown fields are refused.

use serde::{Deserialize, Serialize};

/// Version of the staged input layout.
pub const INPUT_VERSION: u32 = 1;
/// The most pages one input may carry.
pub const MAX_INPUT_PAGES: usize = 100_000;

/// One page of the input.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InputPage {
    /// The page number (Python `int`; pages are ordered by it where the Python path does).
    pub page_number: i64,
    /// The page text.
    pub text: String,
}

/// The staged input object.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TextInput {
    /// [`INPUT_VERSION`].
    pub version: u32,
    /// The pages, in the worker's order.
    pub pages: Vec<InputPage>,
}

/// Checks that the staged input sits below `<prefix>/docproc/` and is a `.json` object (a
/// text operation never reads the upload itself) and is not the result key.
pub fn input_key_allowed(object_key: &str, prefix: &str, result_key: &str) -> bool {
    let below = object_key
        .strip_prefix(prefix)
        .and_then(|rest| rest.strip_prefix("/docproc/"));
    matches!(below, Some(rest) if !rest.is_empty())
        && object_key.ends_with(".json")
        && object_key != result_key
}

impl TextInput {
    /// Parses staged bytes; `None` when they are not an input of this version or carry too
    /// many pages.
    pub fn from_bytes(bytes: &[u8]) -> Option<TextInput> {
        serde_json::from_slice::<TextInput>(bytes)
            .ok()
            .filter(|input| input.version == INPUT_VERSION && input.pages.len() <= MAX_INPUT_PAGES)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_the_staged_input() {
        let input =
            TextInput::from_bytes(br#"{"version":1,"pages":[{"page_number":3,"text":"x"}]}"#);
        assert_eq!(
            input.map(|i| i.pages),
            Some(vec![InputPage {
                page_number: 3,
                text: "x".to_string()
            }])
        );
    }

    #[test]
    fn inputs_must_be_staged_json_below_the_prefix() {
        let prefix = "uploads/o/u/d";
        let result = "uploads/o/u/d/docproc/base/chunk-rust.json";
        assert!(input_key_allowed(
            "uploads/o/u/d/docproc/base/chunk-rust-input.json",
            prefix,
            result
        ));
        for key in [
            "uploads/o/u/d.pdf",
            "uploads/o/u/d/docproc/",
            "uploads/o/u/d/docproc/x.txt",
            "uploads/o/u/d/other/x.json",
            result,
        ] {
            assert!(!input_key_allowed(key, prefix, result), "{key}");
        }
    }

    #[test]
    fn refuses_other_inputs() {
        for raw in [
            &br#"{"version":2,"pages":[]}"#[..],
            br#"{"version":1,"pages":[],"extra":1}"#,
            br#"{"version":1,"pages":[{"page_number":"1","text":"x"}]}"#,
            b"not json",
        ] {
            assert_eq!(TextInput::from_bytes(raw), None);
        }
        let many = format!(
            r#"{{"version":1,"pages":[{}]}}"#,
            vec![r#"{"page_number":1,"text":""}"#; MAX_INPUT_PAGES + 1].join(",")
        );
        assert_eq!(TextInput::from_bytes(many.as_bytes()), None);
    }
}
