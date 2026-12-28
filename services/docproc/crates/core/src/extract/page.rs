//! One page as `_extract_page` of `backend/app/domains/documents/extraction/pdf_engine.py`
//! builds it: tables first, then images, then the text blocks not substantially covered by
//! a table, and the classification inputs (character count, text and image coverage,
//! `requires_ocr`) that `pdf_classifier.py` reads.

use serde::{Deserialize, Serialize};

use super::edges::{raw_edges, table_chars, table_edges};
use super::geometry::{PageGeometry, Rect};
use super::layout::build_blocks;
use super::order::reading_order;
use super::ruled::{find_tables, Detection};
use super::whitespace::{find_candidates, WHITESPACE_CONFIDENCE};
use crate::ocr::quality::{python_len, python_strip};

/// A text block is dropped when this share of its area lies in a table (Python's
/// `_TABLE_OVERLAP_THRESHOLD`).
pub const TABLE_OVERLAP_THRESHOLD: f64 = 0.60;
/// Tables below this detector confidence route the document to the Python path.
pub const ROUTE_MIN_TABLE_CONFIDENCE: f64 = 0.8;
/// The table confidence the Python path records for every table.
pub const PYTHON_TABLE_CONFIDENCE: f64 = 0.9;

/// What to extract.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PageOptions {
    /// Pages with fewer characters need OCR (`OCR_MIN_TEXT_CHARS_PER_PAGE`).
    pub min_chars_per_page: u64,
    /// Detect tables (`PDF_EXTRACTION_ENABLE_TABLES`).
    pub tables: bool,
    /// Report images (`PDF_EXTRACTION_ENABLE_IMAGES`).
    pub images: bool,
    /// Turn whitespace-grid candidates into tables (not done by the Python path).
    pub whitespace_tables: bool,
}

/// Why a document should be extracted by the Python path instead.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RouteReason {
    /// A ruled table this port may read differently from PyMuPDF.
    TableLowConfidence,
    /// Too many paths or rulings to detect tables within the limits.
    TableTooComplex,
    /// A rotated page (coordinates differ from the Python path's).
    RotatedPage,
    /// More glyphs or path segments than the reader takes from one page.
    PageTooComplex,
    /// Paths or images inside form XObjects, which the reader does not place on the page.
    FormContent,
}

impl RouteReason {
    /// The wire value (also the backend's fallback reason).
    pub fn as_str(self) -> &'static str {
        match self {
            RouteReason::TableLowConfidence => "table_low_confidence",
            RouteReason::TableTooComplex => "table_too_complex",
            RouteReason::RotatedPage => "rotated_page",
            RouteReason::PageTooComplex => "page_too_complex",
            RouteReason::FormContent => "form_content",
        }
    }
}

/// How a table was found.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Detector {
    /// Ruling lines (PyMuPDF's `lines` strategy).
    Ruled,
    /// Aligned text without rulings.
    Whitespace,
}

impl Detector {
    /// The wire value.
    pub fn as_str(self) -> &'static str {
        match self {
            Detector::Ruled => "ruled",
            Detector::Whitespace => "whitespace",
        }
    }
}

/// A text block.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Block {
    /// `[x0, y0, x1, y1]`, top-left origin.
    pub bbox: [f64; 4],
    /// Stripped text.
    pub text: String,
    /// Rank in layout reading order (the list itself keeps content-stream order).
    pub reading_order: usize,
}

/// A table.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Table {
    /// Index among the page's detected tables (gaps where one was skipped, as Python).
    pub table_index: usize,
    /// `[x0, y0, x1, y1]`.
    pub bbox: [f64; 4],
    /// Rows.
    pub row_count: usize,
    /// Columns (the longest row).
    pub col_count: usize,
    /// Stripped cell texts, row by row; a missing cell is empty.
    pub rows: Vec<Vec<String>>,
    /// Markdown as `_rows_to_markdown` writes it.
    pub markdown: String,
    /// The detector.
    pub detector: Detector,
    /// Detector confidence (routing); the table block itself records 0.9 as Python does.
    pub detector_confidence: f64,
}

/// An image reference.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Image {
    /// Where it is drawn, when known.
    pub bbox: Option<[f64; 4]>,
}

/// One extracted page.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Page {
    /// 1-based page number.
    pub page_number: u32,
    /// Fixed warning code when the page could not be extracted (its content is empty).
    pub warning: Option<String>,
    /// Page width, points.
    pub width: f64,
    /// Page height, points.
    pub height: f64,
    /// Characters of the text blocks plus the table cells (Python `len`).
    pub char_count: u64,
    /// Text block area over page area, at most 1.
    pub text_coverage_ratio: f64,
    /// Image area over page area, at most 1.
    pub image_coverage_ratio: f64,
    /// Fewer characters than `min_chars_per_page`.
    pub requires_ocr: bool,
    /// Text blocks, content-stream order.
    pub text_blocks: Vec<Block>,
    /// Tables.
    pub tables: Vec<Table>,
    /// Images.
    pub images: Vec<Image>,
    /// Whitespace-grid candidates seen (turned into tables only on request).
    pub whitespace_candidates: usize,
    /// Reasons this page routes the document to the Python path.
    pub route: Vec<RouteReason>,
}

impl Page {
    /// An empty page that could not be extracted (`_empty_page_result`).
    pub fn failed(page_number: u32, warning: &str) -> Page {
        Page {
            page_number,
            warning: Some(warning.to_string()),
            requires_ocr: true,
            ..Page::default()
        }
    }

    /// The page as one section (`page_to_section`): stripped blocks, table markdown, and
    /// image references, joined by blank lines.
    pub fn section_text(&self) -> String {
        let mut parts: Vec<String> = Vec::new();
        for block in &self.text_blocks {
            let stripped = python_strip(&block.text);
            if !stripped.is_empty() {
                parts.push(stripped.to_string());
            }
        }
        for table in &self.tables {
            let stripped = python_strip(&table.markdown);
            if !stripped.is_empty() {
                parts.push(stripped.to_string());
            }
        }
        for _ in &self.images {
            parts.push(format!("[Image on page {}]", self.page_number));
        }
        python_strip(&parts.join("\n\n")).to_string()
    }
}

/// `_rows_to_markdown`.
pub fn rows_to_markdown(rows: &[Vec<String>]) -> String {
    let columns = rows.iter().map(Vec::len).max().unwrap_or(0);
    if rows.is_empty() || columns == 0 {
        return String::new();
    }
    let render = |row: &Vec<String>| {
        let mut cells: Vec<&str> = row.iter().map(|c| python_strip(c)).collect();
        cells.resize(columns, "");
        format!("| {} |", cells.join(" | "))
    };
    let mut lines = vec![render(&rows[0])];
    lines.push(format!("| {} |", vec!["---"; columns].join(" | ")));
    lines.extend(rows[1..].iter().map(render));
    lines.join("\n")
}

fn covered(block: &Rect, tables: &[Rect]) -> bool {
    let area = block.area();
    area > 0.0
        && tables.iter().any(|t| {
            let inter = block.intersect(t);
            !inter.is_empty() && inter.area() / area >= TABLE_OVERLAP_THRESHOLD
        })
}

fn table(
    index: usize,
    bbox: Rect,
    rows: Vec<Vec<String>>,
    detector: Detector,
    confidence: f64,
) -> Table {
    Table {
        table_index: index,
        bbox: bbox.to_array(),
        row_count: rows.len(),
        col_count: rows.iter().map(Vec::len).max().unwrap_or(0),
        markdown: rows_to_markdown(&rows),
        rows,
        detector,
        detector_confidence: confidence,
    }
}

fn detect_tables(
    geometry: &PageGeometry,
    page_number: u32,
    chars: &[super::edges::TableChar],
    page: &mut Page,
) {
    let doctop = geometry.height * f64::from(page_number.saturating_sub(1));
    let detection = match raw_edges(geometry, chars) {
        Some(raw) => find_tables(&table_edges(&raw), chars, doctop),
        None => Detection::TooComplex,
    };
    let Detection::Tables(found) = detection else {
        page.route.push(RouteReason::TableTooComplex);
        return;
    };
    for (index, found) in found.into_iter().enumerate() {
        let rows: Vec<Vec<String>> = found
            .rows
            .iter()
            .map(|row| {
                row.iter()
                    .map(|cell| python_strip(cell.as_deref().unwrap_or("")).to_string())
                    .collect()
            })
            .collect();
        if rows.is_empty() || rows.iter().all(Vec::is_empty) {
            continue;
        }
        if found.confidence < ROUTE_MIN_TABLE_CONFIDENCE
            && !page.route.contains(&RouteReason::TableLowConfidence)
        {
            page.route.push(RouteReason::TableLowConfidence);
        }
        page.tables.push(table(
            index,
            found.bbox,
            rows,
            Detector::Ruled,
            found.confidence,
        ));
    }
}

/// Extracts one page from its geometry.
pub fn analyze_page(page_number: u32, geometry: &PageGeometry, options: &PageOptions) -> Page {
    let mut page = Page {
        page_number,
        width: geometry.width,
        height: geometry.height,
        ..Page::default()
    };
    if geometry.rotation % 360 != 0 {
        page.route.push(RouteReason::RotatedPage);
    }
    page.route.extend(geometry.route.iter().copied());
    let page_area = if geometry.width > 0.0 && geometry.height > 0.0 {
        geometry.width * geometry.height
    } else {
        1.0
    };
    let blocks = build_blocks(geometry);
    if options.tables {
        detect_tables(geometry, page_number, &table_chars(&blocks), &mut page);
    }
    let ruled: Vec<Rect> = page.tables.iter().map(|t| rect(t.bbox)).collect();
    let candidates = if options.tables {
        find_candidates(&blocks, &ruled, geometry.width)
    } else {
        Vec::new()
    };
    page.whitespace_candidates = candidates.len();
    if options.whitespace_tables {
        let first = page
            .tables
            .iter()
            .map(|t| t.table_index + 1)
            .max()
            .unwrap_or(0);
        for (offset, candidate) in candidates.into_iter().enumerate() {
            page.tables.push(table(
                first + offset,
                candidate.bbox,
                candidate.rows,
                Detector::Whitespace,
                WHITESPACE_CONFIDENCE,
            ));
        }
    }
    let mut image_area = 0.0;
    if options.images {
        for image in &geometry.images {
            let bbox = image.filter(|r| !r.is_empty());
            image_area += bbox.map_or(0.0, |r| r.area());
            page.images.push(Image {
                bbox: bbox.map(Rect::to_array),
            });
        }
    }
    let excluded: Vec<Rect> = page.tables.iter().map(|t| rect(t.bbox)).collect();
    let mut boxes = Vec::new();
    let mut text_chars: u64 = 0;
    let mut text_area = 0.0;
    for block in &blocks {
        let Some(bbox) = block.bbox() else {
            continue;
        };
        let text = block.text();
        let stripped = python_strip(&text);
        if stripped.is_empty() || covered(&bbox, &excluded) {
            continue;
        }
        text_chars += python_len(stripped) as u64;
        text_area += bbox.area();
        boxes.push(bbox);
        page.text_blocks.push(Block {
            bbox: bbox.to_array(),
            text: stripped.to_string(),
            reading_order: 0,
        });
    }
    for (block, rank) in page.text_blocks.iter_mut().zip(reading_order(&boxes)) {
        block.reading_order = rank;
    }
    let table_chars: u64 = page
        .tables
        .iter()
        .flat_map(|t| t.rows.iter().flatten())
        .map(|cell| python_len(cell) as u64)
        .sum();
    page.char_count = text_chars + table_chars;
    page.text_coverage_ratio = f64::min(1.0, text_area / page_area);
    page.image_coverage_ratio = f64::min(1.0, image_area / page_area);
    page.requires_ocr = page.char_count < options.min_chars_per_page;
    page
}

fn rect(bbox: [f64; 4]) -> Rect {
    Rect::new(bbox[0], bbox[1], bbox[2], bbox[3])
}

#[cfg(test)]
#[path = "page_tests.rs"]
mod tests;
