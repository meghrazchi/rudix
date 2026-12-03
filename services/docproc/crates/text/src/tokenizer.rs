//! tiktoken encodings through `tiktoken-rs` (the same BPE ranks and split pattern as Python
//! `tiktoken`).
//!
//! The worker resolves the encoding from the embedding model with Python's
//! `resolve_encoding` and sends its name, so model-to-encoding mapping never differs.
//! `encode` is Python's `encode(text, disallowed_special=())` (special-token text is
//! ordinary text); `decode` is Python's `decode`, which replaces invalid UTF-8 (a window
//! that cuts a character) with U+FFFD the way `bytes.decode(errors="replace")` does.

use tiktoken_rs::CoreBPE;

/// The encodings this build carries.
pub const ENCODINGS: [&str; 5] = [
    "cl100k_base",
    "o200k_base",
    "p50k_base",
    "p50k_edit",
    "r50k_base",
];

/// A tiktoken encoding.
#[derive(Clone, Copy)]
pub struct Tokenizer {
    name: &'static str,
    bpe: &'static CoreBPE,
}

impl std::fmt::Debug for Tokenizer {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Tokenizer")
            .field("name", &self.name)
            .finish()
    }
}

impl Tokenizer {
    /// The encoding called `name`; `None` for an encoding this build does not carry.
    pub fn named(name: &str) -> Option<Tokenizer> {
        let (name, bpe): (&'static str, &'static CoreBPE) = match name {
            "cl100k_base" => ("cl100k_base", tiktoken_rs::cl100k_base_singleton()),
            "o200k_base" => ("o200k_base", tiktoken_rs::o200k_base_singleton()),
            "p50k_base" => ("p50k_base", tiktoken_rs::p50k_base_singleton()),
            "p50k_edit" => ("p50k_edit", tiktoken_rs::p50k_edit_singleton()),
            "r50k_base" => ("r50k_base", tiktoken_rs::r50k_base_singleton()),
            _ => return None,
        };
        Some(Tokenizer { name, bpe })
    }

    /// The encoding name.
    pub fn name(&self) -> &'static str {
        self.name
    }

    /// Token ids of `text`, special tokens encoded as ordinary text.
    pub fn encode(&self, text: &str) -> Vec<u32> {
        self.bpe.encode_ordinary(text)
    }

    /// The text of `tokens`, invalid UTF-8 replaced.
    pub fn decode(&self, tokens: &[u32]) -> String {
        let bytes = self.bpe.decode_bytes(tokens).unwrap_or_default();
        String::from_utf8_lossy(&bytes).into_owned()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trips_and_replaces_cut_characters() {
        let tokenizer = Tokenizer::named("cl100k_base");
        assert!(tokenizer.is_some());
        let Some(tokenizer) = tokenizer else { return };
        assert_eq!(tokenizer.name(), "cl100k_base");
        let tokens = tokenizer.encode("hello <|endoftext|> world");
        assert_eq!(tokenizer.decode(&tokens), "hello <|endoftext|> world");
        let emoji = tokenizer.encode("🦀");
        assert!(emoji.len() > 1);
        assert!(tokenizer.decode(&emoji[..1]).contains('\u{fffd}'));
        assert!(format!("{tokenizer:?}").contains("cl100k_base"));
    }

    #[test]
    fn knows_the_listed_encodings_only() {
        for name in ENCODINGS {
            assert_eq!(Tokenizer::named(name).map(|t| t.name()), Some(name));
        }
        assert!(Tokenizer::named("gpt2").is_none());
    }
}
