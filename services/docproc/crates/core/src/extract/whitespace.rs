//! Whitespace-grid table candidates: tables without ruling lines, found from text lines
//! that line up in columns.
//!
//! The Python path (`find_tables`, `lines` strategy) does not detect such tables; it keeps
//! their text as text blocks. So candidates are reported (counted in the result) and only
//! turned into tables when a request asks for it (`whitespace_tables`), which then differs
//! from the Python output on purpose.
//!
//! MuPDF's line rules already split a row at every gap wider than 0.8 em, so the line
//! fragments of a row are its cells. Rows with the same number (at least two) of short
//! fragments whose left or right edges align with the first row of the run, at most two
//! line heights apart, form a candidate when there are at least three of them.

use super::geometry::Rect;
use super::layout::TextBlock;
use crate::ocr::quality::python_strip;

/// Edge alignment tolerance, points.
pub const ALIGN_TOLERANCE: f64 = 3.0;
/// Fewest rows of a candidate.
pub const MIN_ROWS: usize = 3;
/// A cell fragment is at most this share of the page width (text columns are wider).
pub const MAX_CELL_SHARE: f64 = 0.3;
/// Detector confidence of a whitespace table (below the routing threshold).
pub const WHITESPACE_CONFIDENCE: f64 = 0.5;

#[derive(Clone, Debug)]
struct Fragment {
    bbox: Rect,
    text: String,
}

/// One candidate.
#[derive(Clone, Debug, PartialEq)]
pub struct GridCandidate {
    /// Union of its fragments.
    pub bbox: Rect,
    /// Row by row, the stripped fragment texts.
    pub rows: Vec<Vec<String>>,
}

fn centre_y(r: &Rect) -> f64 {
    (r.y0 + r.y1) / 2.0
}

fn rows_of(mut fragments: Vec<Fragment>) -> Vec<Vec<Fragment>> {
    fragments.sort_by(|a, b| {
        centre_y(&a.bbox)
            .total_cmp(&centre_y(&b.bbox))
            .then(a.bbox.x0.total_cmp(&b.bbox.x0))
    });
    let mut rows: Vec<Vec<Fragment>> = Vec::new();
    for fragment in fragments {
        let joins = rows
            .last()
            .and_then(|row| row.first())
            .is_some_and(|first| {
                let height = first.bbox.y1 - first.bbox.y0;
                (centre_y(&fragment.bbox) - centre_y(&first.bbox)).abs() <= height / 2.0
            });
        match rows.last_mut() {
            Some(row) if joins => row.push(fragment),
            _ => rows.push(vec![fragment]),
        }
    }
    for row in &mut rows {
        row.sort_by(|a, b| a.bbox.x0.total_cmp(&b.bbox.x0));
    }
    rows
}

fn aligned(head: &[Fragment], row: &[Fragment]) -> bool {
    head.len() == row.len()
        && head.iter().zip(row).all(|(a, b)| {
            (a.bbox.x0 - b.bbox.x0).abs() <= ALIGN_TOLERANCE
                || (a.bbox.x1 - b.bbox.x1).abs() <= ALIGN_TOLERANCE
        })
}

fn close(run: &mut Vec<Vec<Fragment>>, out: &mut Vec<GridCandidate>) {
    if run.len() >= MIN_ROWS {
        let bbox = run
            .iter()
            .flatten()
            .map(|f| f.bbox)
            .reduce(|a, b| a.union(&b));
        if let Some(bbox) = bbox {
            out.push(GridCandidate {
                bbox,
                rows: run
                    .iter()
                    .map(|row| row.iter().map(|f| f.text.clone()).collect())
                    .collect(),
            });
        }
    }
    run.clear();
}

/// Candidates on a page, outside the `excluded` areas (ruled tables).
pub fn find_candidates(
    blocks: &[TextBlock],
    excluded: &[Rect],
    page_width: f64,
) -> Vec<GridCandidate> {
    let mut fragments = Vec::new();
    for line in blocks.iter().flat_map(|b| &b.lines) {
        let (Some(bbox), text) = (line.bbox, line.text()) else {
            continue;
        };
        let stripped = python_strip(&text);
        let (cx, cy) = ((bbox.x0 + bbox.x1) / 2.0, centre_y(&bbox));
        let inside = excluded
            .iter()
            .any(|r| cx >= r.x0 && cx <= r.x1 && cy >= r.y0 && cy <= r.y1);
        if !stripped.is_empty() && !inside {
            fragments.push(Fragment {
                bbox,
                text: stripped.to_string(),
            });
        }
    }
    let max_width = page_width * MAX_CELL_SHARE;
    let mut out = Vec::new();
    let mut run: Vec<Vec<Fragment>> = Vec::new();
    for row in rows_of(fragments) {
        let cells = row.len() >= 2 && row.iter().all(|f| f.bbox.x1 - f.bbox.x0 <= max_width);
        let continues = cells
            && run.first().is_some_and(|head| aligned(head, &row))
            && run.last().is_some_and(|last| {
                let height = last[0].bbox.y1 - last[0].bbox.y0;
                row[0].bbox.y0 - last[0].bbox.y1 <= 2.0 * height
            });
        if !continues {
            close(&mut run, &mut out);
        }
        if cells {
            run.push(row);
        }
    }
    close(&mut run, &mut out);
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::extract::geometry::{Glyph, PageGeometry};
    use crate::extract::layout::build_blocks;

    fn cells(rows: &[[&str; 3]], top: f64, xs: [f64; 3]) -> Vec<Glyph> {
        let mut glyphs = Vec::new();
        for (r, row) in rows.iter().enumerate() {
            for (text, x) in row.iter().zip(xs) {
                for (i, c) in text.chars().enumerate() {
                    let y = top + 14.0 * r as f64;
                    glyphs.push(Glyph(c, x + 5.0 * i as f64, y, 5.0, 10.0, 1.0, -0.25));
                }
            }
        }
        glyphs
    }

    fn blocks(glyphs: Vec<Glyph>) -> Vec<TextBlock> {
        build_blocks(&PageGeometry {
            width: 600.0,
            height: 800.0,
            glyphs,
            ..PageGeometry::default()
        })
    }

    #[test]
    fn aligned_rows_form_a_candidate() {
        let rows = [
            ["Item", "Qty", "Zone"],
            ["Bolt", "12", "A"],
            ["Nut", "7", "B"],
        ];
        let found = find_candidates(
            &blocks(cells(&rows, 100.0, [72.0, 200.0, 300.0])),
            &[],
            600.0,
        );
        assert_eq!(found.len(), 1);
        assert_eq!(found[0].rows[1], vec!["Bolt", "12", "A"]);
        assert_eq!(found[0].bbox.x0, 72.0);
    }

    #[test]
    fn two_rows_misaligned_rows_and_excluded_areas_are_not_candidates() {
        let two = [["a", "b", "c"], ["d", "e", "f"]];
        assert!(find_candidates(
            &blocks(cells(&two, 100.0, [72.0, 200.0, 300.0])),
            &[],
            600.0
        )
        .is_empty());
        let rows = [["a", "b", "c"], ["d", "e", "f"], ["g", "h", "i"]];
        let mut glyphs = cells(&rows[..2], 100.0, [72.0, 200.0, 300.0]);
        glyphs.extend(cells(&rows[2..], 128.0, [72.0, 250.0, 300.0]));
        assert!(find_candidates(&blocks(glyphs), &[], 600.0).is_empty());
        let aligned = cells(&rows, 100.0, [72.0, 200.0, 300.0]);
        let area = [Rect::new(0.0, 0.0, 600.0, 800.0)];
        assert!(find_candidates(&blocks(aligned.clone()), &area, 600.0).is_empty());
        // Wide fragments are text columns, not cells.
        assert!(find_candidates(&blocks(aligned), &[], 10.0).is_empty());
    }

    #[test]
    fn a_far_row_starts_a_new_run() {
        let rows = [["a", "b", "c"], ["d", "e", "f"], ["g", "h", "i"]];
        let mut glyphs = cells(&rows, 100.0, [72.0, 200.0, 300.0]);
        glyphs.extend(cells(&rows, 400.0, [72.0, 200.0, 300.0]));
        assert_eq!(find_candidates(&blocks(glyphs), &[], 600.0).len(), 2);
        assert!(find_candidates(&[], &[], 600.0).is_empty());
    }
}
