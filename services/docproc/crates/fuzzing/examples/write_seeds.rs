//! Writes the seed corpus of every cargo-fuzz target (R15-07):
//! `cargo run -p docproc-fuzzing --example write_seeds -- fuzz/corpus` creates
//! `fuzz/corpus/<target>/seed-<n>` for `token`, `request`, `text`, `pdf_geometry`, and `pdf`.
#![allow(clippy::expect_used)]

use std::path::PathBuf;

use docproc_fuzzing::seeds;

fn main() {
    let root = PathBuf::from(std::env::args().nth(1).unwrap_or_else(|| "corpus".into()));
    let targets = [
        ("token", seeds::token()),
        ("request", seeds::request()),
        ("text", seeds::text()),
        ("pdf_geometry", seeds::geometry()),
        ("pdf", seeds::pdf()),
    ];
    for (target, inputs) in targets {
        let dir = root.join(target);
        std::fs::create_dir_all(&dir).expect("create the corpus directory");
        for (index, input) in inputs.iter().enumerate() {
            std::fs::write(dir.join(format!("seed-{index}")), input).expect("write a seed");
        }
        println!("{target}: {} seeds", inputs.len());
    }
}
