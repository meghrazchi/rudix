use super::*;
use crate::testing::{fixture_image, tesseract_available};

#[test]
fn recognizes_a_rendered_fixture() {
    let recognizer = TesseractRecognizer::new(None);
    if !tesseract_available(&recognizer) {
        return;
    }
    let image = fixture_image("two_lines.png");
    let Ok(first) = recognizer.recognize(&image, "eng", 200) else {
        unreachable!("recognition failed");
    };
    assert!(
        first.text.contains("Quarterly report shipped on time"),
        "{}",
        first.text
    );
    assert!(first.text.contains("Invoice 2026"));
    assert!((60..=100).contains(&first.mean_confidence));
    // The second call reuses the thread's instance; a language change replaces it.
    let again = recognizer.recognize(&image, "eng", 200);
    assert_eq!(again.map(|r| r.text).ok(), Some(first.text.clone()));
    if recognizer.check("eng+deu") {
        let mixed = recognizer.recognize(&image, "eng+deu", 200);
        assert!(mixed.is_ok_and(|r| r.text.contains("Invoice")));
    }
}

#[test]
fn refuses_bad_images_and_languages() {
    let recognizer = TesseractRecognizer::new(None);
    if !tesseract_available(&recognizer) {
        return;
    }
    let short = PageImage {
        width: 10,
        height: 10,
        pixels: vec![255; 99],
    };
    assert_eq!(
        recognizer.recognize(&short, "eng", 300),
        Err(RecognizeError)
    );
    let blank = PageImage {
        width: 64,
        height: 64,
        pixels: vec![255; 64 * 64],
    };
    let empty = recognizer.recognize(&blank, "eng", 300);
    assert!(empty.is_ok_and(|r| r.text.trim().is_empty()));
    assert!(!recognizer.check("zzz"));
    assert!(!recognizer.check("eng\0"));
    assert_eq!(
        recognizer.recognize(&blank, "zzz", 300),
        Err(RecognizeError)
    );
    let nowhere = TesseractRecognizer::new(Some("/nonexistent/tessdata".into()));
    assert!(!nowhere.check("eng"));
    assert!(!TesseractRecognizer::new(Some("bad\0path".into())).check("eng"));
    assert_eq!(
        format!("{nowhere:?}"),
        "TesseractRecognizer { custom_data_path: true }"
    );
}

#[test]
fn dimensions_must_match_the_buffer() {
    let image = |width, height, len| PageImage {
        width,
        height,
        pixels: vec![0; len],
    };
    assert_eq!(dimensions(&image(3, 2, 6)), Some((3, 2)));
    assert_eq!(dimensions(&image(3, 2, 5)), None);
    assert_eq!(dimensions(&image(0, 2, 0)), None);
    assert_eq!(dimensions(&image(u32::MAX, 1, 0)), None);
    assert_eq!(dimensions(&image(70_000, 70_000, 0)), None);
}

#[test]
fn a_reused_instance_does_not_depend_on_earlier_pages() {
    let recognizer = TesseractRecognizer::new(None);
    if !tesseract_available(&recognizer) {
        return;
    }
    let image = fixture_image("two_lines.png");
    // A different page: the fixture's top half.
    let rows = image.height / 2;
    let top = PageImage {
        width: image.width,
        height: rows,
        pixels: image.pixels[..(image.width * rows) as usize].to_vec(),
    };
    let run = |pages: Vec<PageImage>| {
        let recognizer = recognizer.clone();
        // A new thread, so a new instance: only these pages ran on it.
        std::thread::spawn(move || {
            // Every page runs; the last one's result is compared.
            pages
                .iter()
                .fold(None, |_, page| Some(recognizer.recognize(page, "eng", 200)))
        })
        .join()
        .ok()
        .flatten()
    };
    let fresh = run(vec![image.clone()]);
    assert!(fresh.as_ref().is_some_and(Result::is_ok));
    let after_other = run(vec![top.clone(), top, image.clone(), image]);
    assert_eq!(after_other, fresh);
}
