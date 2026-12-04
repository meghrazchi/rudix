//! Tesseract recognizer (`leptess`). Every pool thread keeps one initialised Tesseract
//! instance for the language set it last used, so the traineddata is loaded once per thread
//! and language set instead of once per page. Pages are handed over as raw grey pixels
//! (`TessBaseAPISetImage`, bounds-checked by the bindings).
//!
//! A reused instance must not carry state from one page (or tenant) to the next: the
//! bindings offer no `ClearAdaptiveClassifier`, so the legacy adaptive classifier (learning
//! and matching) and the document dictionary are switched off when the instance is created
//! ([`ISOLATION_VARIABLES`]). The Python path starts a fresh instance per page, where neither
//! holds anything yet; with the default LSTM engine the switches change no output.

use std::cell::RefCell;
use std::ffi::CString;
use std::fmt;

use leptess::tesseract::TessApi;
use leptess::Variable;

use crate::{PageImage, Recognition, RecognizeError, Recognizer};

/// Tesseract page segmentation mode: fully automatic segmentation without orientation
/// detection (`PSM_AUTO`, the `tesseract` command's default). With it the R15-04 parity run
/// matches the Python goldens (see `docs/roadmap/V1_5_0_OCR_PARITY.md`).
pub const PAGE_SEGMENTATION_MODE: &str = "3";

/// Variables that keep a reused instance stateless across pages: no adaptive learning or
/// matching, no document dictionary.
pub const ISOLATION_VARIABLES: [(Variable, &str); 3] = [
    (Variable::ClassifyEnableLearning, "0"),
    (Variable::ClassifyEnableAdaptiveMatcher, "0"),
    (Variable::TesseditEnableDocDict, "0"),
];

/// Recognizes with Tesseract and the installed traineddata.
#[derive(Clone, Default)]
pub struct TesseractRecognizer {
    data_path: Option<String>,
}

impl fmt::Debug for TesseractRecognizer {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("TesseractRecognizer")
            .field("custom_data_path", &self.data_path.is_some())
            .finish()
    }
}

struct Cached {
    languages: String,
    tesseract: TessApi,
}

thread_local! {
    static INSTANCE: RefCell<Option<Cached>> = const { RefCell::new(None) };
}

/// The image dimensions as Tesseract's C `int`s; `None` when the buffer does not hold
/// exactly `width * height` pixels or a size overflows (the bindings multiply in `int`).
fn dimensions(image: &PageImage) -> Option<(i32, i32)> {
    let width = i32::try_from(image.width).ok()?;
    let height = i32::try_from(image.height).ok()?;
    let size = width.checked_mul(height)?;
    (width > 0 && usize::try_from(size).ok()? == image.pixels.len()).then_some((width, height))
}

impl TesseractRecognizer {
    /// A recognizer reading traineddata from `data_path` (`DOCPROC_TESSDATA_PREFIX`), or
    /// from Tesseract's built-in location when `None`.
    pub fn new(data_path: Option<String>) -> TesseractRecognizer {
        TesseractRecognizer { data_path }
    }

    /// Whether Tesseract starts with `languages` (`+`-joined): the start-up check that the
    /// traineddata is installed.
    pub fn check(&self, languages: &str) -> bool {
        self.create(languages).is_ok()
    }

    fn create(&self, languages: &str) -> Result<TessApi, RecognizeError> {
        if languages.contains('\0') || self.data_path.as_deref().is_some_and(|p| p.contains('\0')) {
            return Err(RecognizeError);
        }
        let mut tesseract =
            TessApi::new(self.data_path.as_deref(), languages).map_err(|_| RecognizeError)?;
        let settings = [(Variable::TesseditPagesegMode, PAGE_SEGMENTATION_MODE)]
            .into_iter()
            .chain(ISOLATION_VARIABLES);
        for (variable, value) in settings {
            let value = CString::new(value).map_err(|_| RecognizeError)?;
            tesseract
                .raw
                .set_variable(variable.as_cstr(), &value)
                .map_err(|_| RecognizeError)?;
        }
        Ok(tesseract)
    }
}

impl Recognizer for TesseractRecognizer {
    fn recognize(
        &self,
        image: &PageImage,
        languages: &str,
        dpi: u32,
    ) -> Result<Recognition, RecognizeError> {
        let (width, height) = dimensions(image).ok_or(RecognizeError)?;
        INSTANCE.with(|cell| {
            let mut slot = cell.borrow_mut();
            if slot
                .as_ref()
                .is_none_or(|cached| cached.languages != languages)
            {
                // Drop the old instance first: one set of traineddata per thread.
                *slot = None;
                *slot = Some(Cached {
                    languages: languages.to_string(),
                    tesseract: self.create(languages)?,
                });
            }
            let Some(cached) = slot.as_mut() else {
                return Err(RecognizeError);
            };
            let tesseract = &mut cached.tesseract;
            tesseract
                .raw
                .set_image(&image.pixels, width, height, 1, width)
                .map_err(|_| RecognizeError)?;
            tesseract.set_source_resolution(i32::try_from(dpi).unwrap_or(300));
            let text = tesseract.get_utf8_text().map_err(|_| RecognizeError)?;
            Ok(Recognition {
                text,
                mean_confidence: tesseract.mean_text_conf(),
            })
        })
    }
}

#[cfg(test)]
#[path = "tesseract_tests.rs"]
mod tests;
