//! Fuzz target bodies of rudix-docproc (R15-07), on the stable toolchain.
//!
//! Each body takes arbitrary bytes and drives one entry point that parses data an attacker
//! may control: the token ([`targets::token`]), the request and its options and the stored
//! results read back ([`targets::request`]), the staged text input with normalization, DLP,
//! language, and every chunking strategy ([`targets::text`]), the page analysis over
//! arbitrary geometry ([`targets::pdf_geometry`]), and PDFium itself when it is bound
//! ([`targets::PdfTarget`]). A body must never panic, hang, or allocate without bound; any
//! input that makes it do so is a bug.
//!
//! The `fuzz/` crate (cargo-fuzz, nightly, libFuzzer) wraps these bodies; the tests of this
//! crate run the same bodies over the seeds of [`seeds`] and deterministic mutations of them
//! ([`mutate`]) on every `cargo test`, so the targets cannot rot between fuzzing runs.
//!
//! DOCX has no entry point here: DOCX and TXT extraction stay in Python (R15-06 decision),
//! where `backend/tests/test_docx_mutation_r15_07.py` mutates the DOCX corpus instead.

pub mod mutate;
pub mod seeds;
pub mod targets;
