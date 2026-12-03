//! What the PDF reader hands the analysis: glyphs, vector paths, and images of one page, in
//! page space with the origin at the top left (MuPDF's convention, which the Python path's
//! coordinates use). The PDFium adapter (`docproc-pdf`) converts PDFium's bottom-left space;
//! the parity tooling exports the same shape from PyMuPDF.

use serde::{Deserialize, Serialize};

use super::page::RouteReason;

/// An axis-aligned rectangle, top-left origin.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Rect {
    /// Left.
    pub x0: f64,
    /// Top.
    pub y0: f64,
    /// Right.
    pub x1: f64,
    /// Bottom.
    pub y1: f64,
}

impl Rect {
    /// A rectangle from its edges.
    pub const fn new(x0: f64, y0: f64, x1: f64, y1: f64) -> Rect {
        Rect { x0, y0, x1, y1 }
    }

    /// Width times height; 0 for an empty or inverted rectangle (`fitz.Rect.get_area`).
    pub fn area(&self) -> f64 {
        if self.is_empty() {
            0.0
        } else {
            (self.x1 - self.x0) * (self.y1 - self.y0)
        }
    }

    /// No area (`fitz.Rect.is_empty`).
    pub fn is_empty(&self) -> bool {
        self.x0 >= self.x1 || self.y0 >= self.y1
    }

    /// The intersection (possibly empty), as `fitz.Rect & fitz.Rect`.
    pub fn intersect(&self, other: &Rect) -> Rect {
        Rect::new(
            self.x0.max(other.x0),
            self.y0.max(other.y0),
            self.x1.min(other.x1),
            self.y1.min(other.y1),
        )
    }

    /// The smallest rectangle holding both.
    pub fn union(&self, other: &Rect) -> Rect {
        Rect::new(
            self.x0.min(other.x0),
            self.y0.min(other.y0),
            self.x1.max(other.x1),
            self.y1.max(other.y1),
        )
    }

    /// The four edges as an array (`[x0, y0, x1, y1]`).
    pub fn to_array(self) -> [f64; 4] {
        [self.x0, self.y0, self.x1, self.y1]
    }
}

/// A point, top-left origin.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Point {
    /// Horizontal.
    pub x: f64,
    /// Vertical (down).
    pub y: f64,
}

/// One glyph as the content stream draws it: `[char, origin x, baseline y, advance, font
/// size, ascender, descender]`. Ascender and descender are font units per size (MuPDF's
/// `fz_font_ascender`, descender negative), so the glyph box is
/// `(x, y - ascender * size, x + advance, y - descender * size)`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Glyph(
    pub char,
    pub f64,
    pub f64,
    pub f64,
    pub f64,
    pub f64,
    pub f64,
);

impl Glyph {
    /// The character.
    pub fn ch(&self) -> char {
        self.0
    }
    /// Origin x.
    pub fn x(&self) -> f64 {
        self.1
    }
    /// Baseline y.
    pub fn y(&self) -> f64 {
        self.2
    }
    /// Advance width, points.
    pub fn advance(&self) -> f64 {
        self.3
    }
    /// Font size, points.
    pub fn size(&self) -> f64 {
        self.4
    }

    /// The text box MuPDF's structured text gives the glyph (font ascender to descender).
    pub fn text_box(&self) -> Rect {
        Rect::new(
            self.1,
            self.2 - self.5 * self.4,
            self.1 + self.3,
            self.2 - self.6 * self.4,
        )
    }

    /// The box with "small glyph heights" (height = font size), which PyMuPDF's table
    /// finder uses for its characters.
    pub fn small_box(&self, x0: f64, x1: f64) -> Rect {
        let span = self.5 - self.6;
        let ascender = if span > 0.0 { self.5 / span } else { 1.0 };
        let top = self.2 - self.4 * ascender;
        Rect::new(x0, top, x1, top + self.4)
    }
}

/// One drawing operation of a path, as PyMuPDF's `get_drawings` items.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(tag = "k", rename_all = "snake_case")]
pub enum PathItem {
    /// A straight line.
    Line {
        /// Start.
        a: Point,
        /// End.
        b: Point,
    },
    /// An axis-aligned rectangle.
    Rect {
        /// The rectangle.
        r: Rect,
    },
    /// A quadrilateral: upper left, upper right, lower left, lower right.
    Quad {
        /// Corners.
        q: [Point; 4],
    },
    /// A curve (ignored by table detection, but part of the path's box).
    Curve,
}

/// One vector path.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct PathShape {
    /// The path's bounding box (PyMuPDF's `rect`).
    pub rect: Rect,
    /// The path is closed (`closePath`).
    #[serde(default)]
    pub closed: bool,
    /// Drawing items in order.
    pub items: Vec<PathItem>,
}

/// Everything the analysis reads from one page.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct PageGeometry {
    /// Page width, points (the rotated page, as `page.rect`).
    pub width: f64,
    /// Page height, points.
    pub height: f64,
    /// Page rotation, degrees.
    #[serde(default)]
    pub rotation: u32,
    /// Glyphs in content-stream order.
    #[serde(default)]
    pub glyphs: Vec<Glyph>,
    /// Vector paths in drawing order.
    #[serde(default)]
    pub paths: Vec<PathShape>,
    /// One entry per image the page uses: where it is drawn, or `None` when unknown.
    #[serde(default)]
    pub images: Vec<Option<Rect>>,
    /// Reasons the reader found to route the document to the Python path (a page it could
    /// not read completely).
    #[serde(default)]
    pub route: Vec<RouteReason>,
}

impl PageGeometry {
    /// The page rectangle.
    pub fn rect(&self) -> Rect {
        Rect::new(0.0, 0.0, self.width, self.height)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rect_operations_follow_fitz() {
        let a = Rect::new(0.0, 0.0, 10.0, 10.0);
        let b = Rect::new(5.0, 5.0, 20.0, 8.0);
        assert_eq!(a.intersect(&b), Rect::new(5.0, 5.0, 10.0, 8.0));
        assert_eq!(a.union(&b), Rect::new(0.0, 0.0, 20.0, 10.0));
        assert_eq!(a.area(), 100.0);
        assert!(Rect::new(1.0, 1.0, 1.0, 5.0).is_empty());
        assert_eq!(Rect::new(3.0, 0.0, 1.0, 5.0).area(), 0.0);
        assert_eq!(a.to_array(), [0.0, 0.0, 10.0, 10.0]);
    }

    #[test]
    fn glyph_boxes_match_mupdf() {
        // Helvetica 14 pt at baseline 72: the values PyMuPDF reports.
        let glyph = Glyph('T', 72.0, 72.0, 8.554, 14.0, 1.075, -0.299);
        let text = glyph.text_box();
        assert!((text.y0 - 56.95).abs() < 1e-9);
        assert!((text.y1 - 76.186).abs() < 1e-9);
        let small = glyph.small_box(72.0, 80.554);
        assert!((small.y0 - 61.046_57).abs() < 1e-4);
        assert!((small.y1 - small.y0 - 14.0).abs() < 1e-9);
        let flat = Glyph('x', 0.0, 10.0, 1.0, 10.0, 0.0, 0.0);
        assert_eq!(flat.small_box(0.0, 1.0).y0, 0.0);
        assert_eq!((flat.ch(), flat.x(), flat.y()), ('x', 0.0, 10.0));
        assert_eq!((flat.advance(), flat.size()), (1.0, 10.0));
    }

    #[test]
    fn geometry_parses_the_export_layout() {
        let json = r#"{"width": 612, "height": 792,
            "glyphs": [["A", 72, 72, 7.3, 11, 1.075, -0.299]],
            "paths": [{"rect": {"x0": 1, "y0": 2, "x1": 3, "y1": 4}, "closed": true,
                       "items": [{"k": "line", "a": {"x": 1, "y": 2}, "b": {"x": 3, "y": 2}},
                                 {"k": "curve"}]}],
            "images": [null, {"x0": 0, "y0": 0, "x1": 10, "y1": 10}]}"#;
        let page: PageGeometry = serde_json::from_str(json).unwrap_or_default();
        assert_eq!(page.glyphs.len(), 1);
        assert_eq!(page.paths[0].items.len(), 2);
        assert_eq!(page.images[1].map(|r| r.area()), Some(100.0));
        assert_eq!(page.rect().x1, 612.0);
        assert_eq!(page.rotation, 0);
    }
}
