//! Runs every fuzz body over its seeds and deterministic mutations of them on the stable
//! toolchain (R15-07). Coverage-guided fuzzing is `cargo fuzz` (services/docproc/fuzz); this
//! keeps the bodies compiling and passing between fuzzing runs. `DOCPROC_FUZZ_SMOKE_ROUNDS`
//! raises the number of mutations per seed (default 200).
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::time::{Duration, Instant};

use docproc_fuzzing::mutate::{mutate, Rng};
use docproc_fuzzing::{seeds, targets};

fn rounds() -> usize {
    std::env::var("DOCPROC_FUZZ_SMOKE_ROUNDS")
        .ok()
        .and_then(|value| value.parse().ok())
        .unwrap_or(200)
}

/// Runs `body` over every seed and `rounds()` mutations of each; a slow input fails the test
/// (a fuzz body must stay fast on small inputs).
fn smoke(name: &str, seeds: Vec<Vec<u8>>, body: impl Fn(&[u8])) {
    let mut rng = Rng::new(0x5eed_0000 + name.len() as u64);
    let budget = Duration::from_secs(20);
    for seed in &seeds {
        let started = Instant::now();
        body(seed);
        assert!(started.elapsed() < budget, "{name}: seed too slow");
        for _ in 0..rounds() {
            let input = mutate(seed, &mut rng);
            let started = Instant::now();
            body(&input);
            assert!(
                started.elapsed() < budget,
                "{name}: input too slow: {input:?}"
            );
        }
    }
}

#[test]
fn token_target() {
    smoke("token", seeds::token(), targets::token);
}

#[test]
fn request_target() {
    smoke("request", seeds::request(), targets::request);
}

#[test]
fn text_target() {
    smoke("text", seeds::text(), targets::text);
}

#[test]
fn pdf_geometry_target() {
    smoke("pdf_geometry", seeds::geometry(), targets::pdf_geometry);
}

#[test]
fn pdf_target_without_pdfium_checks_the_header_only() {
    smoke("pdf", seeds::pdf(), |data| targets::pdf(None, data));
}

#[test]
fn pdf_target_is_absent_only_when_no_library_is_configured() {
    assert!(targets::PdfTarget::for_library(None).is_none());
}

#[test]
#[should_panic(expected = "DOCPROC_PDFIUM_LIBRARY is set but PDFium does not bind")]
fn pdf_target_with_an_unloadable_library_fails_loudly() {
    let missing = std::path::Path::new("/nonexistent/docproc-fuzz/libpdfium.so");
    let _ = targets::PdfTarget::for_library(Some(missing));
}

#[test]
fn geometry_decoding_covers_every_item_kind() {
    let geometry = targets::geometry_of(&seeds::geometry()[0]);
    assert_eq!(geometry.width, 50.0 + 120.0 * 4.0);
    assert_eq!(geometry.rotation, 0);
    assert_eq!(geometry.glyphs.len(), 4);
    assert_eq!(geometry.paths.len(), 4);
    assert_eq!(geometry.images.len(), 1);
    let rect_and_rotation = targets::geometry_of(&[0, 0, 1, 2, 0, 1, 0, 2, 0, 3, 0, 4]);
    assert_eq!(rect_and_rotation.rotation, 90);
    assert_eq!(rect_and_rotation.paths.len(), 1);
    assert!(targets::geometry_of(&[]).glyphs.is_empty());
}

#[test]
fn empty_inputs_are_ignored() {
    targets::token(&[]);
    targets::request(&[]);
    targets::text(&[]);
    targets::pdf_geometry(&[]);
}
