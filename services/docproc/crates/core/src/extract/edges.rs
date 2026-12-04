//! Table edges from vector paths: PyMuPDF's `make_edges` (with `clean_graphics`) and
//! pdfplumber's `merge_edges`, as `page.find_tables()` runs them with the default settings
//! (`lines` strategy, snap, join, and intersection tolerance 3, minimum edge length 3).
//!
//! Float arithmetic follows the Python code operation by operation, so snapped coordinates
//! compare equal exactly where they do in Python.

use super::geometry::{PageGeometry, PathItem, Point, Rect};
use super::layout::TextBlock;

/// Snap, join, and intersection tolerance; also the minimum edge length.
pub const TOLERANCE: f64 = 3.0;

/// Edge orientation.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Orientation {
    /// Horizontal (`top == bottom`).
    H,
    /// Vertical (anything else).
    V,
}

/// One edge.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Edge {
    /// Left.
    pub x0: f64,
    /// Top.
    pub top: f64,
    /// Right.
    pub x1: f64,
    /// Bottom.
    pub bottom: f64,
    /// Orientation.
    pub orientation: Orientation,
}

impl Edge {
    fn length(&self) -> f64 {
        match self.orientation {
            Orientation::H => self.x1 - self.x0,
            Orientation::V => self.bottom - self.top,
        }
    }

    /// The edge's identity in pdfplumber (`obj_to_bbox`), as bit patterns.
    pub fn key(&self) -> [u64; 4] {
        [
            self.x0.to_bits(),
            self.top.to_bits(),
            self.x1.to_bits(),
            self.bottom.to_bits(),
        ]
    }
}

/// A character as the table finder sees it (PyMuPDF `make_chars`, small glyph heights).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct TableChar {
    /// The character.
    pub c: char,
    /// Its small-glyph box.
    pub bbox: Rect,
}

/// The table finder's characters: block by block, line by line, each line sorted by `x0`.
pub fn table_chars(blocks: &[TextBlock]) -> Vec<TableChar> {
    let mut chars = Vec::new();
    for block in blocks {
        for line in &block.lines {
            let mut row: Vec<TableChar> = line
                .chars
                .iter()
                .map(|c| TableChar {
                    c: c.c,
                    bbox: c.small,
                })
                .collect();
            row.sort_by(|a, b| a.bbox.x0.total_cmp(&b.bbox.x0));
            chars.extend(row);
        }
    }
    chars
}

fn make_line(a: Point, b: Point, clip: &Rect) -> Option<Edge> {
    if !((a.x - b.x).abs() <= TOLERANCE || (a.y - b.y).abs() <= TOLERANCE) {
        return None;
    }
    let (mut x0, mut x1) = (a.x.min(b.x), a.x.max(b.x));
    let (mut y0, mut y1) = (a.y.min(b.y), a.y.max(b.y));
    if x0 > clip.x1 || x1 < clip.x0 || y0 > clip.y1 || y1 < clip.y0 {
        return None;
    }
    x0 = x0.max(clip.x0);
    x1 = x1.min(clip.x1);
    y0 = y0.max(clip.y0);
    y1 = y1.min(clip.y1);
    if x1 - x0 == 0.0 && y1 - y0 == 0.0 {
        return None;
    }
    Some(Edge {
        x0,
        top: y0,
        x1,
        bottom: y1,
        orientation: if y0 == y1 {
            Orientation::H
        } else {
            Orientation::V
        },
    })
}

fn neighbors(r1: &Rect, r2: &Rect) -> bool {
    let within = |v: f64, lo: f64, hi: f64| lo - TOLERANCE <= v && v <= hi + TOLERANCE;
    let near = |a: &Rect, b: &Rect| {
        (within(a.x0, b.x0, b.x1) || within(a.x1, b.x0, b.x1))
            && (within(a.y0, b.y0, b.y1) || within(a.y1, b.y0, b.y1))
    };
    near(r1, r2) || near(r2, r1)
}

/// PyMuPDF's `chars_in_rect`. Its character `y0`/`y1` are PDF (bottom-up) coordinates
/// while the rectangle is top-down; the comparison is kept exactly as written.
fn chars_in_rect(chars: &[TableChar], rect: &Rect, height: f64) -> bool {
    chars.iter().any(|c| {
        let (y0, y1) = (height - c.bbox.y1, height - c.bbox.y0);
        rect.x0 <= c.bbox.x0 && c.bbox.x1 <= rect.x1 && rect.y0 <= y0 && rect.y1 >= y1
    })
}

/// The most distinct path boxes `clean_graphics` joins (the work is quadratic in them).
pub const MAX_PATH_BOXES: usize = 5_000;

/// `clean_graphics`: path boxes joined into clusters of neighbours; clusters with a
/// character inside become table border candidates. `None` beyond [`MAX_PATH_BOXES`].
fn graphic_clusters(page: &PageGeometry, chars: &[TableChar]) -> Option<Vec<Rect>> {
    let mut seen: std::collections::HashSet<[u64; 4]> = std::collections::HashSet::new();
    let mut rects: Vec<Rect> = Vec::new();
    for path in &page.paths {
        let r = path.rect;
        if seen.insert([
            r.x0.to_bits(),
            r.y0.to_bits(),
            r.x1.to_bits(),
            r.y1.to_bits(),
        ]) {
            rects.push(r);
            if rects.len() > MAX_PATH_BOXES {
                return None;
            }
        }
    }
    rects.sort_by(|a, b| {
        (a.y1, a.x0, a.y0, a.x1)
            .partial_cmp(&(b.y1, b.x0, b.y0, b.x1))
            .unwrap_or(std::cmp::Ordering::Equal)
    });
    let mut clusters = Vec::new();
    while !rects.is_empty() {
        let mut first = rects[0];
        let mut repeat = true;
        while repeat {
            repeat = false;
            let mut i = rects.len() - 1;
            while i > 0 {
                if neighbors(&first, &rects[i]) {
                    first = first.union(&rects[i]);
                    rects.remove(i);
                    repeat = true;
                }
                i -= 1;
            }
        }
        if chars_in_rect(chars, &first, page.height) {
            clusters.push(first);
        }
        rects.remove(0);
    }
    Some(clusters)
}

fn rect_edges(rect: &Rect, clip: &Rect, out: &mut Vec<Edge>) {
    let r = Rect::new(
        rect.x0.min(rect.x1),
        rect.y0.min(rect.y1),
        rect.x0.max(rect.x1),
        rect.y0.max(rect.y1),
    );
    let (w, h) = (r.x1 - r.x0, r.y1 - r.y0);
    let p = |x: f64, y: f64| Point { x, y };
    let lines: Vec<(Point, Point)> = if w <= TOLERANCE && w < h {
        let x = (r.x1 + r.x0).abs() / 2.0;
        vec![(p(x, r.y0), p(x, r.y1))]
    } else if h <= TOLERANCE && h < w {
        let y = (r.y1 + r.y0).abs() / 2.0;
        vec![(p(r.x0, y), p(r.x1, y))]
    } else {
        let (tl, tr, bl, br) = (p(r.x0, r.y0), p(r.x1, r.y0), p(r.x0, r.y1), p(r.x1, r.y1));
        vec![(tl, bl), (bl, br), (br, tr), (tr, tl)]
    };
    out.extend(lines.into_iter().filter_map(|(a, b)| make_line(a, b, clip)));
}

/// The raw edges of the page (before merging), in PyMuPDF's order; `None` when the page
/// has more path boxes than [`MAX_PATH_BOXES`].
pub fn raw_edges(page: &PageGeometry, chars: &[TableChar]) -> Option<Vec<Edge>> {
    let clusters = graphic_clusters(page, chars)?;
    let clip = page.rect();
    let mut edges = Vec::new();
    for path in &page.paths {
        let mut items = path.items.clone();
        if path.closed {
            if let (Some(PathItem::Line { a: first, .. }), Some(PathItem::Line { b: last, .. })) =
                (items.first().cloned(), items.last().cloned())
            {
                items.push(PathItem::Line { a: last, b: first });
            }
        }
        for item in &items {
            match item {
                PathItem::Line { a, b } => edges.extend(make_line(*a, *b, &clip)),
                PathItem::Rect { r } => rect_edges(r, &clip, &mut edges),
                PathItem::Quad {
                    q: [ul, ur, ll, lr],
                } => {
                    for (a, b) in [(ul, ll), (ll, lr), (lr, ur), (ur, ul)] {
                        edges.extend(make_line(*a, *b, &clip));
                    }
                }
                PathItem::Curve => {}
            }
        }
    }
    for b in clusters {
        let p = |x: f64, y: f64| Point { x, y };
        let (tl, tr, bl, br) = (p(b.x0, b.y0), p(b.x1, b.y0), p(b.x0, b.y1), p(b.x1, b.y1));
        for (a, z) in [(tl, tr), (bl, br), (tl, bl), (tr, br)] {
            edges.extend(make_line(a, z, &clip));
        }
    }
    Some(edges)
}

/// pdfplumber's `cluster_list` on sorted unique values: a value joins the current cluster
/// when it is within `tolerance` of the previous value. Returns the cluster index of each
/// input value.
pub fn cluster_indexes(values: &[f64], tolerance: f64) -> Vec<usize> {
    let mut unique: Vec<f64> = values.to_vec();
    unique.sort_by(f64::total_cmp);
    unique.dedup();
    let mut ids = Vec::with_capacity(unique.len());
    let mut current = 0;
    for (i, value) in unique.iter().enumerate() {
        if i > 0 && *value > unique[i - 1] + tolerance {
            current += 1;
        }
        ids.push(current);
    }
    values
        .iter()
        .map(|v| {
            let at = unique.partition_point(|u| u.total_cmp(v).is_lt());
            ids.get(at).copied().unwrap_or(0)
        })
        .collect()
}

/// pdfplumber's `cluster_objects`: groups in cluster order, input order within a group.
pub fn cluster_groups<T: Clone>(
    items: &[T],
    key: impl Fn(&T) -> f64,
    tolerance: f64,
) -> Vec<Vec<T>> {
    let values: Vec<f64> = items.iter().map(&key).collect();
    let ids = cluster_indexes(&values, tolerance);
    let count = ids.iter().copied().max().map_or(0, |m| m + 1);
    let mut groups: Vec<Vec<T>> = vec![Vec::new(); count];
    for (item, id) in items.iter().zip(ids) {
        groups[id].push(item.clone());
    }
    groups.retain(|g| !g.is_empty());
    groups
}

fn snap(edges: Vec<Edge>, orientation: Orientation) -> Vec<Edge> {
    let value = |e: &Edge| match orientation {
        Orientation::V => e.x0,
        Orientation::H => e.top,
    };
    let mut out = Vec::with_capacity(edges.len());
    for cluster in cluster_groups(&edges, value, TOLERANCE) {
        let sum = cluster.iter().fold(0.0_f64, |s, e| s + value(e));
        let average = sum / cluster.len() as f64;
        for mut e in cluster {
            let shift = average - value(&e);
            match orientation {
                Orientation::V => {
                    e.x0 += shift;
                    e.x1 += shift;
                }
                Orientation::H => {
                    e.top += shift;
                    e.bottom += shift;
                }
            }
            out.push(e);
        }
    }
    out
}

fn join(mut group: Vec<Edge>) -> Vec<Edge> {
    let horizontal = group[0].orientation == Orientation::H;
    let start = |e: &Edge| if horizontal { e.x0 } else { e.top };
    group.sort_by(|a, b| start(a).total_cmp(&start(b)));
    let mut joined: Vec<Edge> = vec![group[0]];
    for e in group.into_iter().skip(1) {
        let Some(last) = joined.last_mut() else {
            continue;
        };
        if horizontal {
            if e.x0 <= last.x1 + TOLERANCE {
                last.x1 = last.x1.max(e.x1);
            } else {
                joined.push(e);
            }
        } else if e.top <= last.bottom + TOLERANCE {
            last.bottom = last.bottom.max(e.bottom);
        } else {
            joined.push(e);
        }
    }
    joined
}

/// `TableFinder.get_edges` for the `lines` strategy: vertical then horizontal edges of at
/// least one point, snapped, joined, then at least [`TOLERANCE`] long.
pub fn table_edges(raw: &[Edge]) -> Vec<Edge> {
    let long = |e: &&Edge| e.length() >= 1.0;
    let v: Vec<Edge> = raw
        .iter()
        .filter(|e| e.orientation == Orientation::V)
        .filter(long)
        .copied()
        .collect();
    let h: Vec<Edge> = raw
        .iter()
        .filter(|e| e.orientation == Orientation::H)
        .filter(long)
        .copied()
        .collect();
    let mut snapped = snap(v, Orientation::V);
    snapped.extend(snap(h, Orientation::H));
    let group_key = |e: &Edge| {
        (
            e.orientation,
            match e.orientation {
                Orientation::H => e.top,
                Orientation::V => e.x0,
            },
        )
    };
    snapped.sort_by(|a, b| {
        let (oa, va) = group_key(a);
        let (ob, vb) = group_key(b);
        oa.cmp(&ob).then(va.total_cmp(&vb))
    });
    let mut merged = Vec::new();
    let mut group: Vec<Edge> = Vec::new();
    for e in snapped {
        if group.last().is_some_and(|g| group_key(g) != group_key(&e)) {
            merged.extend(join(std::mem::take(&mut group)));
        }
        group.push(e);
    }
    if !group.is_empty() {
        merged.extend(join(group));
    }
    merged.retain(|e| e.length() >= TOLERANCE);
    merged
}

#[cfg(test)]
#[path = "edges_tests.rs"]
mod tests;
