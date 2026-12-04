//! cargo-fuzz target `text` (R15-07); the body is `docproc_fuzzing::targets::text`.
#![no_main]

use libfuzzer_sys::fuzz_target;

fuzz_target!(|data: &[u8]| docproc_fuzzing::targets::text(data));
