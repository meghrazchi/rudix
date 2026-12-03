//! PDFium reader (`pdfium-render`, library bound at run time from `DOCPROC_PDFIUM_LIBRARY`).
//! The binding is made once per process and shared with the OCR rasterizer
//! ([`bind_pdfium`]); the `thread_safe` feature serializes every PDFium call.
//!
//! Geometry is converted to the top-left page space of the Python path: `y = height - y`.
//! Glyphs come from PDFium's text page in content order, without the characters PDFium
//! generates itself (spaces and line breaks; the analysis adds spaces by MuPDF's rules). A
//! glyph's advance and the font ascender and descender come from its loose box (font
//! ascent and descent). Paths become lines, rectangles (a closed four-corner axis-aligned
//! subpath, which is how PDFium returns the `re` operator), and curves. Paths and images
//! inside form XObjects are not placed; a page with them routes the document to Python, as
//! does a page with more than [`MAX_PAGE_IMAGES`] images or forms nested deeper than
//! [`MAX_FORM_DEPTH`] (`page_too_complex`).

use std::fmt;
use std::path::Path;
use std::sync::Arc;

use docproc_core::extract::geometry::{Glyph, PageGeometry, PathItem, PathShape, Point, Rect};
use docproc_core::extract::RouteReason;
use pdfium_render::prelude::{
    PdfDocument, PdfPage, PdfPageObject, PdfPageObjectCommon, PdfPageObjectsCommon,
    PdfPageRenderRotation, PdfPathSegmentType, PdfPathSegments, PdfQuadPoints, Pdfium, PdfiumError,
    PdfiumInternalError,
};

use crate::{
    OpenError, PageError, PdfPages, PdfSource, MAX_FORM_DEPTH, MAX_PAGE_GLYPHS, MAX_PAGE_IMAGES,
    MAX_PAGE_SEGMENTS,
};

/// The PDFium library could not be loaded or bound. No path or loader message is kept.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BindError;

/// Binds the PDFium shared library at `library` (once per process).
pub fn bind_pdfium(library: &Path) -> Result<Arc<Pdfium>, BindError> {
    let bindings = Pdfium::bind_to_library(library).map_err(|_| BindError)?;
    Ok(Arc::new(Pdfium::new(bindings)))
}

/// Reads documents with PDFium.
pub struct PdfiumSource {
    pdfium: Arc<Pdfium>,
}

impl fmt::Debug for PdfiumSource {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("PdfiumSource")
    }
}

impl PdfiumSource {
    /// A source over a bound library.
    pub fn new(pdfium: Arc<Pdfium>) -> PdfiumSource {
        PdfiumSource { pdfium }
    }
}

/// Maps a load error: a password error is an encrypted document, anything else malformed.
pub fn open_error(error: &PdfiumError) -> OpenError {
    match error {
        PdfiumError::PdfiumLibraryInternalError(PdfiumInternalError::PasswordError) => {
            OpenError::Encrypted
        }
        _ => OpenError::Malformed,
    }
}

impl PdfSource for PdfiumSource {
    fn open<'a>(&'a self, pdf: &'a [u8]) -> Result<Box<dyn PdfPages + 'a>, OpenError> {
        let document = self
            .pdfium
            .load_pdf_from_byte_slice(pdf, None)
            .map_err(|error| open_error(&error))?;
        Ok(Box::new(PdfiumPages { document }))
    }
}

struct PdfiumPages<'a> {
    document: PdfDocument<'a>,
}

/// A rectangle from PDFium's bottom-up page space to the top-down one.
pub fn flip(left: f32, bottom: f32, right: f32, top: f32, height: f64) -> Rect {
    Rect::new(
        f64::from(left),
        height - f64::from(top),
        f64::from(right),
        height - f64::from(bottom),
    )
}

/// Turns one subpath into items: a closed axis-aligned four-corner subpath is a rectangle
/// (PDFium's form of `re`), anything else its lines (curves marked).
pub fn subpath_items(points: &[Point], curves: bool, closed: bool, out: &mut Vec<PathItem>) {
    if curves {
        out.push(PathItem::Curve);
    }
    let corners = match points {
        [a, b, c, d] if closed => Some([*a, *b, *c, *d]),
        [a, b, c, d, e] if a.x == e.x && a.y == e.y => Some([*a, *b, *c, *d]),
        _ => None,
    };
    if let Some(corners) = corners.filter(|c| !curves && axis_aligned(c)) {
        let xs = corners.map(|p| p.x);
        let ys = corners.map(|p| p.y);
        let min = |v: [f64; 4]| v.into_iter().fold(f64::INFINITY, f64::min);
        let max = |v: [f64; 4]| v.into_iter().fold(f64::NEG_INFINITY, f64::max);
        out.push(PathItem::Rect {
            r: Rect::new(min(xs), min(ys), max(xs), max(ys)),
        });
        return;
    }
    for pair in points.windows(2) {
        out.push(PathItem::Line {
            a: pair[0],
            b: pair[1],
        });
    }
}

fn axis_aligned(c: &[Point; 4]) -> bool {
    let edge = |a: &Point, b: &Point| a.x == b.x || a.y == b.y;
    edge(&c[0], &c[1]) && edge(&c[1], &c[2]) && edge(&c[2], &c[3]) && edge(&c[3], &c[0])
}

fn rect_of(bounds: &PdfQuadPoints, height: f64) -> Rect {
    let r = bounds.to_rect();
    flip(
        r.left().value,
        r.bottom().value,
        r.right().value,
        r.top().value,
        height,
    )
}

fn path_shape(object: &PdfPageObject, height: f64, budget: &mut usize) -> Option<PathShape> {
    let path = object.as_path_object()?;
    let rect = rect_of(&path.bounds().ok()?, height);
    let matrix = path.matrix().ok()?;
    let segments = path.segments().transform(matrix);
    let mut items = Vec::new();
    let mut current: Vec<Point> = Vec::new();
    let (mut curves, mut closed) = (false, false);
    for segment in segments.iter() {
        *budget = budget.checked_sub(1)?;
        let (x, y) = segment.point();
        let point = Point {
            x: f64::from(x.value),
            y: height - f64::from(y.value),
        };
        match segment.segment_type() {
            PdfPathSegmentType::MoveTo => {
                subpath_items(&current, curves, closed, &mut items);
                current = vec![point];
                curves = false;
            }
            PdfPathSegmentType::BezierTo => {
                curves = true;
                current.push(point);
            }
            _ => current.push(point),
        }
        closed = segment.is_close();
    }
    subpath_items(&current, curves, closed, &mut items);
    Some(PathShape {
        rect,
        closed,
        items,
    })
}

/// What a form XObject holds, as far as routing goes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FormScan {
    /// Not a form, or a form with text only.
    Plain,
    /// Paths or images inside the form (`form_content`).
    Graphics,
    /// Nested deeper than [`MAX_FORM_DEPTH`] (`page_too_complex`).
    TooDeep,
}

/// The route reason of a scan, if any.
pub fn form_route(scan: FormScan) -> Option<RouteReason> {
    match scan {
        FormScan::Plain => None,
        FormScan::Graphics => Some(RouteReason::FormContent),
        FormScan::TooDeep => Some(RouteReason::PageTooComplex),
    }
}

fn scan_form(object: &PdfPageObject, depth: usize) -> FormScan {
    let Some(form) = object.as_x_object_form_object() else {
        return FormScan::Plain;
    };
    if depth >= MAX_FORM_DEPTH {
        return FormScan::TooDeep;
    }
    for child in form.iter() {
        if child.as_path_object().is_some() || child.as_image_object().is_some() {
            return FormScan::Graphics;
        }
        let scan = scan_form(&child, depth + 1);
        if scan != FormScan::Plain {
            return scan;
        }
    }
    FormScan::Plain
}

/// Adds `reason` once.
pub fn push_route(route: &mut Vec<RouteReason>, reason: RouteReason) {
    if !route.contains(&reason) {
        route.push(reason);
    }
}

fn glyphs(page: &PdfPage, height: f64, geometry: &mut PageGeometry) -> Result<(), PageError> {
    let text = page.text().map_err(|_| PageError)?;
    for ch in text.chars().iter() {
        if ch.is_generated().unwrap_or(false) {
            continue;
        }
        if geometry.glyphs.len() >= MAX_PAGE_GLYPHS {
            geometry.route.push(RouteReason::PageTooComplex);
            break;
        }
        let (Ok((ox, oy)), Ok(bounds)) = (ch.origin(), ch.loose_bounds()) else {
            continue;
        };
        let size = f64::from(ch.scaled_font_size().value);
        let (ox, oy) = (f64::from(ox.value), f64::from(oy.value));
        let unit = if size > 0.0 { size } else { 1.0 };
        geometry.glyphs.push(Glyph(
            ch.unicode_char().unwrap_or('\u{fffd}'),
            ox,
            height - oy,
            (f64::from(bounds.right().value) - ox).max(0.0),
            size,
            (f64::from(bounds.top().value) - oy) / unit,
            (f64::from(bounds.bottom().value) - oy) / unit,
        ));
    }
    Ok(())
}

impl PdfPages for PdfiumPages<'_> {
    fn page_count(&self) -> u32 {
        u32::try_from(self.document.pages().len()).unwrap_or(0)
    }

    fn geometry(&self, page_number: u32) -> Result<PageGeometry, PageError> {
        let index = page_number
            .checked_sub(1)
            .and_then(|index| i32::try_from(index).ok())
            .ok_or(PageError)?;
        let page = self.document.pages().get(index).map_err(|_| PageError)?;
        let height = f64::from(page.height().value);
        let mut geometry = PageGeometry {
            width: f64::from(page.width().value),
            height,
            rotation: match page.rotation() {
                Ok(PdfPageRenderRotation::Degrees90) => 90,
                Ok(PdfPageRenderRotation::Degrees180) => 180,
                Ok(PdfPageRenderRotation::Degrees270) => 270,
                _ => 0,
            },
            ..PageGeometry::default()
        };
        glyphs(&page, height, &mut geometry)?;
        let mut budget = MAX_PAGE_SEGMENTS;
        for object in page.objects().iter() {
            if object.as_image_object().is_some() {
                if geometry.images.len() >= MAX_PAGE_IMAGES {
                    push_route(&mut geometry.route, RouteReason::PageTooComplex);
                    break;
                }
                geometry
                    .images
                    .push(object.bounds().ok().map(|b| rect_of(&b, height)));
            } else if object.as_path_object().is_some() {
                match path_shape(&object, height, &mut budget) {
                    Some(shape) => geometry.paths.push(shape),
                    None if budget == 0 => {
                        push_route(&mut geometry.route, RouteReason::PageTooComplex);
                        break;
                    }
                    None => {}
                }
            } else if let Some(reason) = form_route(scan_form(&object, 0)) {
                push_route(&mut geometry.route, reason);
            }
        }
        Ok(geometry)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn p(x: f64, y: f64) -> Point {
        Point { x, y }
    }

    #[test]
    fn a_missing_library_does_not_bind() {
        assert_eq!(
            bind_pdfium(Path::new("/nonexistent/libpdfium.so")).err(),
            Some(BindError)
        );
    }

    #[test]
    fn load_errors_map_to_open_errors() {
        let password = PdfiumError::PdfiumLibraryInternalError(PdfiumInternalError::PasswordError);
        let format = PdfiumError::PdfiumLibraryInternalError(PdfiumInternalError::FormatError);
        assert_eq!(open_error(&password), OpenError::Encrypted);
        assert_eq!(open_error(&format), OpenError::Malformed);
    }

    #[test]
    fn form_scans_route_by_reason_once() {
        assert_eq!(form_route(FormScan::Plain), None);
        assert_eq!(
            form_route(FormScan::Graphics),
            Some(RouteReason::FormContent)
        );
        assert_eq!(
            form_route(FormScan::TooDeep),
            Some(RouteReason::PageTooComplex)
        );
        let mut route = vec![RouteReason::FormContent];
        push_route(&mut route, RouteReason::FormContent);
        push_route(&mut route, RouteReason::PageTooComplex);
        push_route(&mut route, RouteReason::PageTooComplex);
        assert_eq!(
            route,
            vec![RouteReason::FormContent, RouteReason::PageTooComplex]
        );
    }

    #[test]
    fn rectangles_flip_to_the_top_left_origin() {
        assert_eq!(
            flip(10.0, 700.0, 50.0, 742.0, 792.0),
            Rect::new(10.0, 50.0, 50.0, 92.0)
        );
    }

    #[test]
    fn closed_four_corner_subpaths_are_rectangles() {
        let square = [p(0.0, 0.0), p(10.0, 0.0), p(10.0, 5.0), p(0.0, 5.0)];
        let mut items = Vec::new();
        subpath_items(&square, false, true, &mut items);
        assert_eq!(
            items,
            vec![PathItem::Rect {
                r: Rect::new(0.0, 0.0, 10.0, 5.0)
            }]
        );
        // Explicitly returning to the start is the same rectangle.
        let mut back = square.to_vec();
        back.push(p(0.0, 0.0));
        let mut items = Vec::new();
        subpath_items(&back, false, false, &mut items);
        assert_eq!(items.len(), 1);
        // Open: three lines. Slanted: lines. Curved: a curve marker and lines.
        let mut items = Vec::new();
        subpath_items(&square, false, false, &mut items);
        assert_eq!(items.len(), 3);
        let skew = [p(0.0, 0.0), p(10.0, 1.0), p(10.0, 5.0), p(0.0, 5.0)];
        let mut items = Vec::new();
        subpath_items(&skew, false, true, &mut items);
        assert_eq!(items.len(), 3);
        let mut items = Vec::new();
        subpath_items(&square, true, true, &mut items);
        assert_eq!(items[0], PathItem::Curve);
        let mut items = Vec::new();
        subpath_items(&[], false, false, &mut items);
        assert!(items.is_empty());
    }
}
