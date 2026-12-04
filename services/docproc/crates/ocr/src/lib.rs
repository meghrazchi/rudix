//! OCR for rudix-docproc (R15-04): pages are rasterized with PDFium and recognized with
//! Tesseract, several pages at once on a bounded thread pool.
//!
//! The two native libraries sit behind [`Rasterizer`] and [`Recognizer`], so the page
//! pipeline ([`OcrEngine`]) is tested without them. PDFium is bound at run time
//! ([`PdfiumRasterizer::bind`]); when it is missing the service still starts and `/v1/ocr`
//! answers `not_implemented`, so the backend falls back to the Python path.

pub mod engine;
pub mod pdfium;
pub mod tesseract;

#[cfg(test)]
mod testing;

use std::fmt;

pub use engine::{OcrEngine, OcrJob};
pub use pdfium::PdfiumRasterizer;
pub use tesseract::TesseractRecognizer;

/// A rasterized page: 8-bit grey pixels, row after row, no padding. Handed to Tesseract
/// as raw pixels (decoding an encoded image through Leptonica costs more than recognition).
#[derive(Clone, PartialEq, Eq)]
pub struct PageImage {
    /// Width, pixels.
    pub width: u32,
    /// Height, pixels.
    pub height: u32,
    /// `width * height` grey values.
    pub pixels: Vec<u8>,
}

impl fmt::Debug for PageImage {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("PageImage")
            .field("width", &self.width)
            .field("height", &self.height)
            .field("bytes", &self.pixels.len())
            .finish()
    }
}

/// Packs 8-bit grey pixels stored with `stride` bytes per row into a [`PageImage`].
/// `None` when the buffer is shorter than the image or the image is empty.
pub fn grey_image(width: u32, height: u32, stride: usize, pixels: &[u8]) -> Option<PageImage> {
    let row = width as usize;
    let rows = height as usize;
    if row == 0 || rows == 0 || stride < row || pixels.len() < stride.checked_mul(rows)? {
        return None;
    }
    let mut packed = Vec::with_capacity(row.checked_mul(rows)?);
    for line in pixels.chunks(stride).take(rows) {
        packed.extend_from_slice(&line[..row]);
    }
    Some(PageImage {
        width,
        height,
        pixels: packed,
    })
}

/// The document could not be opened (corrupt, encrypted, not a PDF). No detail is kept.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct OpenError;

/// A page could not be measured or rendered. No detail is kept.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct RenderError;

/// A page could not be recognized. No detail is kept.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct RecognizeError;

/// One open document.
pub trait RasterDocument {
    /// Number of pages.
    fn page_count(&self) -> u32;
    /// Width and height of a 1-based page, in points.
    fn page_size(&self, page_number: u32) -> Result<(f32, f32), RenderError>;
    /// Renders a 1-based page to `width` x `height` grey pixels.
    fn render(&self, page_number: u32, width: u32, height: u32) -> Result<PageImage, RenderError>;
}

/// Opens documents for rendering. Rendering runs on one thread per job (PDFium is not
/// thread safe); recognition runs on the pool.
pub trait Rasterizer: Send + Sync + fmt::Debug {
    /// Opens `pdf`.
    fn open<'a>(&'a self, pdf: &'a [u8]) -> Result<Box<dyn RasterDocument + 'a>, OpenError>;
}

/// What Tesseract returned for a page.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Recognition {
    /// UTF-8 text, unstripped.
    pub text: String,
    /// `MeanTextConf`: mean word confidence, 0 to 100.
    pub mean_confidence: i32,
}

/// Recognizes page images. Called from several pool threads at once.
pub trait Recognizer: Send + Sync + fmt::Debug {
    /// Recognizes `image` with the `+`-joined Tesseract `languages`, at `dpi`.
    fn recognize(
        &self,
        image: &PageImage,
        languages: &str,
        dpi: u32,
    ) -> Result<Recognition, RecognizeError>;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn grey_image_drops_row_padding() {
        let pixels = [1, 2, 9, 3, 4, 9];
        let image = grey_image(2, 2, 3, &pixels);
        let Some(image) = image else {
            unreachable!("valid buffer refused");
        };
        assert_eq!(image.pixels, vec![1, 2, 3, 4]);
        assert_eq!(
            format!("{image:?}"),
            "PageImage { width: 2, height: 2, bytes: 4 }"
        );
        assert_eq!(grey_image(2, 2, 1, &pixels), None);
        assert_eq!(grey_image(2, 3, 3, &pixels), None);
        assert_eq!(grey_image(0, 2, 3, &pixels), None);
        assert_eq!(grey_image(2, 0, 3, &pixels), None);
    }
}
