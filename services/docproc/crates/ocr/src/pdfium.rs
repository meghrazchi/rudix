//! PDFium rasterizer (`pdfium-render`, library bound at run time from
//! `DOCPROC_PDFIUM_LIBRARY`). PDFium is not thread safe: the `thread_safe` feature of
//! `pdfium-render` serializes every call, and the engine renders from one thread per job.

use std::fmt;
use std::path::Path;
use std::sync::Arc;

use pdfium_render::prelude::{PdfBitmapFormat, PdfDocument, PdfRenderConfig, Pdfium};

use crate::{grey_image, OpenError, PageImage, RasterDocument, Rasterizer, RenderError};

/// The PDFium library could not be loaded or bound. No path or loader message is kept.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BindError;

/// Renders pages with PDFium.
pub struct PdfiumRasterizer {
    pdfium: Arc<Pdfium>,
}

impl fmt::Debug for PdfiumRasterizer {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("PdfiumRasterizer")
    }
}

impl PdfiumRasterizer {
    /// Binds the PDFium shared library at `library`. Binding happens once per process;
    /// a second call fails.
    pub fn bind(library: &Path) -> Result<PdfiumRasterizer, BindError> {
        let bindings = Pdfium::bind_to_library(library).map_err(|_| BindError)?;
        Ok(PdfiumRasterizer::from_pdfium(Arc::new(Pdfium::new(
            bindings,
        ))))
    }

    /// A rasterizer over a library already bound (shared with PDF extraction, R15-05).
    pub fn from_pdfium(pdfium: Arc<Pdfium>) -> PdfiumRasterizer {
        PdfiumRasterizer { pdfium }
    }
}

struct PdfiumDocument<'a> {
    document: PdfDocument<'a>,
}

fn index(page_number: u32) -> Result<i32, RenderError> {
    page_number
        .checked_sub(1)
        .and_then(|index| i32::try_from(index).ok())
        .ok_or(RenderError)
}

impl RasterDocument for PdfiumDocument<'_> {
    fn page_count(&self) -> u32 {
        u32::try_from(self.document.pages().len()).unwrap_or(0)
    }

    fn page_size(&self, page_number: u32) -> Result<(f32, f32), RenderError> {
        let page = self
            .document
            .pages()
            .get(index(page_number)?)
            .map_err(|_| RenderError)?;
        Ok((page.width().value, page.height().value))
    }

    fn render(&self, page_number: u32, width: u32, height: u32) -> Result<PageImage, RenderError> {
        let page = self
            .document
            .pages()
            .get(index(page_number)?)
            .map_err(|_| RenderError)?;
        let pixel_width = i32::try_from(width).map_err(|_| RenderError)?;
        let pixel_height = i32::try_from(height).map_err(|_| RenderError)?;
        // Grey output, form fields drawn (as MuPDF renders them), white background.
        let config = PdfRenderConfig::new()
            .set_fixed_size(pixel_width, pixel_height)
            .set_format(PdfBitmapFormat::Gray)
            .render_form_data(true);
        let bitmap = page.render_with_config(&config).map_err(|_| RenderError)?;
        let pixels = bitmap.as_raw_bytes();
        let rows = usize::try_from(bitmap.height()).map_err(|_| RenderError)?;
        let stride = pixels.len().checked_div(rows).ok_or(RenderError)?;
        grey_image(width, height, stride, &pixels).ok_or(RenderError)
    }
}

impl Rasterizer for PdfiumRasterizer {
    fn open<'a>(&'a self, pdf: &'a [u8]) -> Result<Box<dyn RasterDocument + 'a>, OpenError> {
        let document = self
            .pdfium
            .load_pdf_from_byte_slice(pdf, None)
            .map_err(|_| OpenError)?;
        Ok(Box::new(PdfiumDocument { document }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn page_numbers_map_to_indexes() {
        assert_eq!(index(1), Ok(0));
        assert_eq!(index(0), Err(RenderError));
        assert_eq!(index(u32::MAX), Err(RenderError));
    }

    #[test]
    fn a_missing_library_does_not_bind() {
        let bound = PdfiumRasterizer::bind(Path::new("/nonexistent/libpdfium.so"));
        assert_eq!(bound.err(), Some(BindError));
    }
}
