//! Helpers shared by the unit tests: fixtures, fakes, and the native-library checks.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::path::PathBuf;

use crate::{PageImage, TesseractRecognizer};

/// The crate's fixture directory.
pub fn fixtures() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures")
}

/// Decodes an 8-bit grey PNG fixture.
pub fn fixture_image(name: &str) -> PageImage {
    let file = std::fs::File::open(fixtures().join(name)).unwrap();
    let mut reader = png::Decoder::new(std::io::BufReader::new(file))
        .read_info()
        .unwrap();
    let mut pixels = vec![0; reader.output_buffer_size().unwrap()];
    let info = reader.next_frame(&mut pixels).unwrap();
    assert_eq!(info.color_type, png::ColorType::Grayscale);
    assert_eq!(info.bit_depth, png::BitDepth::Eight);
    pixels.truncate(info.buffer_size());
    PageImage {
        width: info.width,
        height: info.height,
        pixels,
    }
}

/// Whether Tesseract with `eng` traineddata is usable. Without it the Tesseract tests
/// skip, unless `DOCPROC_REQUIRE_TESSERACT` is set (CI), where they fail.
pub fn tesseract_available(recognizer: &TesseractRecognizer) -> bool {
    if recognizer.check("eng") {
        return true;
    }
    assert!(
        std::env::var_os("DOCPROC_REQUIRE_TESSERACT").is_none(),
        "Tesseract with eng traineddata is required (DOCPROC_REQUIRE_TESSERACT)"
    );
    eprintln!("skipped: Tesseract with eng traineddata is not installed");
    false
}
