//! Ruled-line tables: pdfplumber's intersections, cells, and table grouping as PyMuPDF's
//! `TableFinder` runs them, then `Table.rows` and `Table.extract`.
//!
//! Each table also gets a detector confidence, used to route documents whose tables this
//! port may read differently from PyMuPDF to the Python path: a grid with missing (merged)
//! cells, or a character straddling a cell border, lowers it.

use std::collections::{HashMap, HashSet};

use super::edges::{Edge, Orientation, TableChar, TOLERANCE};
use super::geometry::Rect;
use super::words::{extract_text, DocChar};

/// Confidence of a complete grid with every character inside one cell.
pub const CONFIDENCE_CLEAN: f64 = 1.0;
/// Confidence of a grid with missing cells (merged cells or ragged rows).
pub const CONFIDENCE_INCOMPLETE: f64 = 0.6;
/// Confidence when a character lies across a cell border.
pub const CONFIDENCE_STRADDLING: f64 = 0.5;

type Key = (u64, u64);

fn key(x: f64, y: f64) -> Key {
    (x.to_bits(), y.to_bits())
}

#[derive(Default)]
struct Vertex {
    v: HashSet<[u64; 4]>,
    h: HashSet<[u64; 4]>,
}

/// One detected table: its cells (`None` where the grid has no cell) and text.
#[derive(Clone, Debug, PartialEq)]
pub struct RuledTable {
    /// Bounding box of the cells.
    pub bbox: Rect,
    /// Row by row, one entry per distinct column start; `None` for a missing cell.
    pub rows: Vec<Vec<Option<String>>>,
    /// Detector confidence (routing), 0 to 1.
    pub confidence: f64,
}

/// Intersections of vertical and horizontal edges, in point order.
fn intersections(edges: &[Edge]) -> (Vec<(f64, f64)>, HashMap<Key, Vertex>) {
    let mut v: Vec<&Edge> = edges
        .iter()
        .filter(|e| e.orientation == Orientation::V)
        .collect();
    let mut h: Vec<&Edge> = edges
        .iter()
        .filter(|e| e.orientation == Orientation::H)
        .collect();
    v.sort_by(|a, b| a.x0.total_cmp(&b.x0).then(a.top.total_cmp(&b.top)));
    h.sort_by(|a, b| a.top.total_cmp(&b.top).then(a.x0.total_cmp(&b.x0)));
    let mut points = Vec::new();
    let mut map: HashMap<Key, Vertex> = HashMap::new();
    for ve in &v {
        for he in &h {
            if ve.top <= he.top + TOLERANCE
                && ve.bottom >= he.top - TOLERANCE
                && ve.x0 >= he.x0 - TOLERANCE
                && ve.x0 <= he.x1 + TOLERANCE
            {
                let vertex = map.entry(key(ve.x0, he.top)).or_insert_with(|| {
                    points.push((ve.x0, he.top));
                    Vertex::default()
                });
                vertex.v.insert(ve.key());
                vertex.h.insert(he.key());
            }
        }
    }
    points.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.total_cmp(&b.1)));
    (points, map)
}

fn connects(map: &HashMap<Key, Vertex>, a: (f64, f64), b: (f64, f64)) -> bool {
    let (Some(va), Some(vb)) = (map.get(&key(a.0, a.1)), map.get(&key(b.0, b.1))) else {
        return false;
    };
    (a.0 == b.0 && !va.v.is_disjoint(&vb.v)) || (a.1 == b.1 && !va.h.is_disjoint(&vb.h))
}

/// `intersections_to_cells`: for each point, the smallest cell it is the top-left of.
fn cells(points: &[(f64, f64)], map: &HashMap<Key, Vertex>) -> Vec<Rect> {
    let mut out = Vec::new();
    for (i, &pt) in points.iter().enumerate() {
        let rest = &points[i + 1..];
        let below: Vec<(f64, f64)> = rest.iter().copied().filter(|p| p.0 == pt.0).collect();
        let right: Vec<(f64, f64)> = rest.iter().copied().filter(|p| p.1 == pt.1).collect();
        'search: for &b in &below {
            if !connects(map, pt, b) {
                continue;
            }
            for &r in &right {
                if !connects(map, pt, r) {
                    continue;
                }
                let corner = (r.0, b.1);
                if map.contains_key(&key(corner.0, corner.1))
                    && connects(map, corner, r)
                    && connects(map, corner, b)
                {
                    out.push(Rect::new(pt.0, pt.1, corner.0, corner.1));
                    break 'search;
                }
            }
        }
    }
    out
}

fn corners(cell: &Rect) -> [Key; 4] {
    [
        key(cell.x0, cell.y0),
        key(cell.x0, cell.y1),
        key(cell.x1, cell.y0),
        key(cell.x1, cell.y1),
    ]
}

/// `cells_to_tables`: greedy grouping of cells that share a corner, in pdfplumber's order.
fn group(cells: Vec<Rect>) -> Vec<Vec<Rect>> {
    let mut remaining = cells;
    let mut tables = Vec::new();
    let mut current: Vec<Rect> = Vec::new();
    let mut seen: HashSet<Key> = HashSet::new();
    while !remaining.is_empty() {
        let before = current.len();
        let mut index = 0;
        while index < remaining.len() {
            let cell = remaining[index];
            let cell_corners = corners(&cell);
            if current.is_empty() || cell_corners.iter().any(|c| seen.contains(c)) {
                seen.extend(cell_corners);
                current.push(cell);
                remaining.remove(index);
            } else {
                index += 1;
            }
        }
        if current.len() == before {
            tables.push(std::mem::take(&mut current));
            seen.clear();
        }
    }
    if !current.is_empty() {
        tables.push(current);
    }
    tables
}

fn bbox_of(cells: &[Rect]) -> Option<Rect> {
    cells.iter().copied().reduce(|a, b| a.union(&b))
}

fn distinct(values: impl Iterator<Item = f64>) -> usize {
    values.map(f64::to_bits).collect::<HashSet<_>>().len()
}

fn has_text(chars: &[TableChar], r: &Rect) -> bool {
    chars.iter().any(|c| {
        let b = &c.bbox;
        !is_white(c.c) && b.x0 < r.x1 && b.x1 > r.x0 && b.y0 < r.y1 && b.y1 > r.y0
    })
}

/// Python's `string.whitespace`.
fn is_white(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\n' | '\r' | '\x0b' | '\x0c')
}

fn mid_inside(c: &TableChar, r: &Rect) -> bool {
    let h_mid = (c.bbox.x0 + c.bbox.x1) / 2.0;
    let v_mid = (c.bbox.y0 + c.bbox.y1) / 2.0;
    h_mid >= r.x0 && h_mid < r.x1 && v_mid >= r.y0 && v_mid < r.y1
}

fn rows_of(cells: &[Rect]) -> Vec<Vec<Option<Rect>>> {
    let mut sorted = cells.to_vec();
    sorted.sort_by(|a, b| a.y0.total_cmp(&b.y0).then(a.x0.total_cmp(&b.x0)));
    let mut xs: Vec<f64> = cells.iter().map(|c| c.x0).collect();
    xs.sort_by(f64::total_cmp);
    xs.dedup();
    let mut rows = Vec::new();
    let mut start = 0;
    while start < sorted.len() {
        let top = sorted[start].y0;
        let end = start + sorted[start..].iter().take_while(|c| c.y0 == top).count();
        let mut by_x: HashMap<u64, Rect> = HashMap::new();
        for cell in &sorted[start..end] {
            by_x.insert(cell.x0.to_bits(), *cell);
        }
        rows.push(xs.iter().map(|x| by_x.get(&x.to_bits()).copied()).collect());
        start = end;
    }
    rows
}

fn straddles(chars: &[DocChar], cell: &Rect) -> bool {
    chars.iter().any(|c| {
        let area = c.ch.bbox.area();
        !is_white(c.ch.c) && area > 0.0 && c.ch.bbox.intersect(cell).area() < 0.5 * area
    })
}

fn extract(cells: &[Rect], chars: &[DocChar]) -> (Vec<Vec<Option<String>>>, f64) {
    let rows = rows_of(cells);
    let mut confidence = CONFIDENCE_CLEAN;
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        if row.iter().any(Option::is_none) {
            confidence = confidence.min(CONFIDENCE_INCOMPLETE);
        }
        let present: Vec<Rect> = row.iter().flatten().copied().collect();
        let Some(row_box) = bbox_of(&present) else {
            out.push(vec![None; row.len()]);
            continue;
        };
        let row_chars: Vec<DocChar> = chars
            .iter()
            .filter(|c| mid_inside(&c.ch, &row_box))
            .copied()
            .collect();
        let mut texts = Vec::with_capacity(row.len());
        for cell in row {
            texts.push(cell.map(|cell| {
                let inside: Vec<DocChar> = row_chars
                    .iter()
                    .filter(|c| mid_inside(&c.ch, &cell))
                    .copied()
                    .collect();
                if straddles(&inside, &cell) {
                    confidence = confidence.min(CONFIDENCE_STRADDLING);
                }
                extract_text(&inside)
            }));
        }
        out.push(texts);
    }
    (out, confidence)
}

/// The most intersections a page may have before table detection is skipped (the work is
/// quadratic in them); the document is then routed to the Python path.
pub const MAX_INTERSECTIONS: usize = 4_000;

/// The most vertical-by-horizontal edge pairs a page may have before table detection is
/// skipped.
pub const MAX_EDGE_PAIRS: usize = 4_000_000;

/// Outcome of table detection on one page.
#[derive(Clone, Debug, PartialEq)]
pub enum Detection {
    /// The tables found (possibly none), in PyMuPDF's order.
    Tables(Vec<RuledTable>),
    /// The page has too many ruling intersections to analyse within the limits.
    TooComplex,
}

/// Tables of a page from its merged edges and characters. `doctop_offset` is
/// `page_height * page_index`, as PyMuPDF adds it.
pub fn find_tables(edges: &[Edge], chars: &[TableChar], doctop_offset: f64) -> Detection {
    let vertical = edges
        .iter()
        .filter(|e| e.orientation == Orientation::V)
        .count();
    if vertical.saturating_mul(edges.len() - vertical) > MAX_EDGE_PAIRS {
        return Detection::TooComplex;
    }
    let (points, map) = intersections(edges);
    if points.len() > MAX_INTERSECTIONS {
        return Detection::TooComplex;
    }
    let found = cells(&points, &map);
    let mut tables: Vec<(Vec<Rect>, Rect)> = group(found)
        .into_iter()
        .filter_map(|cells| {
            let bbox = bbox_of(&cells)?;
            let ok = distinct(cells.iter().map(|c| c.x1)) >= 2
                && distinct(cells.iter().map(|c| c.x0)) >= 2
                && has_text(chars, &bbox);
            ok.then_some((cells, bbox))
        })
        .collect();
    tables.sort_by(|a, b| {
        let first = |cells: &[Rect]| {
            cells
                .iter()
                .map(|c| (c.y0, c.x0))
                .fold((f64::INFINITY, f64::INFINITY), |m, v| {
                    if v.0 < m.0 || (v.0 == m.0 && v.1 < m.1) {
                        v
                    } else {
                        m
                    }
                })
        };
        let (ka, kb) = (first(&a.0), first(&b.0));
        ka.0.total_cmp(&kb.0).then(ka.1.total_cmp(&kb.1))
    });
    let doc_chars: Vec<DocChar> = chars
        .iter()
        .map(|c| DocChar {
            ch: *c,
            doctop: c.bbox.y0 + doctop_offset,
        })
        .collect();
    Detection::Tables(
        tables
            .into_iter()
            .map(|(cells, bbox)| {
                let (rows, confidence) = extract(&cells, &doc_chars);
                RuledTable {
                    bbox,
                    rows,
                    confidence,
                }
            })
            .collect(),
    )
}

#[cfg(test)]
#[path = "ruled_tests.rs"]
mod tests;
