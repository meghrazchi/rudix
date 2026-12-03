use super::*;

fn h(x0: f64, x1: f64, y: f64) -> Edge {
    Edge {
        x0,
        top: y,
        x1,
        bottom: y,
        orientation: Orientation::H,
    }
}

fn v(x: f64, y0: f64, y1: f64) -> Edge {
    Edge {
        x0: x,
        top: y0,
        x1: x,
        bottom: y1,
        orientation: Orientation::V,
    }
}

/// A full grid with column lines at `xs` and row lines at `ys`.
pub(crate) fn grid(xs: &[f64], ys: &[f64]) -> Vec<Edge> {
    let (left, right) = (xs[0], xs[xs.len() - 1]);
    let (top, bottom) = (ys[0], ys[ys.len() - 1]);
    let mut edges: Vec<Edge> = ys.iter().map(|y| h(left, right, *y)).collect();
    edges.extend(xs.iter().map(|x| v(*x, top, bottom)));
    edges
}

fn text(word: &str, x: f64, top: f64) -> Vec<TableChar> {
    word.chars()
        .enumerate()
        .map(|(i, c)| TableChar {
            c,
            bbox: Rect::new(
                x + 5.0 * i as f64,
                top,
                x + 5.0 * (i + 1) as f64,
                top + 10.0,
            ),
        })
        .collect()
}

fn tables(detection: Detection) -> Vec<RuledTable> {
    match detection {
        Detection::Tables(tables) => tables,
        Detection::TooComplex => Vec::new(),
    }
}

#[test]
fn a_two_by_two_grid_reads_row_by_row() {
    let edges = grid(&[0.0, 100.0, 200.0], &[0.0, 30.0, 60.0]);
    let mut chars = text("Name", 10.0, 10.0);
    chars.extend(text("Qty", 110.0, 10.0));
    chars.extend(text("Bolt", 10.0, 40.0));
    chars.extend(text("12", 110.0, 40.0));
    let found = tables(find_tables(&edges, &chars, 0.0));
    assert_eq!(found.len(), 1);
    assert_eq!(found[0].bbox, Rect::new(0.0, 0.0, 200.0, 60.0));
    let some = |s: &str| Some(s.to_string());
    assert_eq!(
        found[0].rows,
        vec![
            vec![some("Name"), some("Qty")],
            vec![some("Bolt"), some("12")]
        ]
    );
    assert_eq!(found[0].confidence, CONFIDENCE_CLEAN);
}

#[test]
fn empty_cells_read_as_empty_text() {
    let edges = grid(&[0.0, 100.0, 200.0], &[0.0, 30.0, 60.0]);
    let chars = text("Only", 10.0, 10.0);
    let found = tables(find_tables(&edges, &chars, 792.0));
    assert_eq!(
        found[0].rows[1],
        vec![Some(String::new()), Some(String::new())]
    );
}

#[test]
fn a_merged_cell_lowers_the_confidence() {
    // Header spans both columns: no vertical line through the first row's middle.
    let mut edges = grid(&[0.0, 200.0], &[0.0, 30.0, 60.0]);
    edges.push(v(100.0, 30.0, 60.0));
    let mut chars = text("Head", 10.0, 10.0);
    chars.extend(text("a", 10.0, 40.0));
    chars.extend(text("b", 110.0, 40.0));
    let found = tables(find_tables(&edges, &chars, 0.0));
    assert_eq!(found.len(), 1);
    assert_eq!(found[0].rows[0], vec![Some("Head".to_string()), None]);
    assert_eq!(found[0].confidence, CONFIDENCE_INCOMPLETE);
}

#[test]
fn a_character_across_a_border_lowers_the_confidence() {
    let edges = grid(&[0.0, 100.0, 200.0], &[0.0, 30.0, 60.0]);
    let mut chars = text("x", 10.0, 10.0);
    // Centre at 101 (the right cell), 6 of its 10 points inside: still clean.
    chars.push(TableChar {
        c: 'W',
        bbox: Rect::new(96.0, 40.0, 106.0, 50.0),
    });
    // Whitespace is never counted.
    chars.push(TableChar {
        c: ' ',
        bbox: Rect::new(150.0, 20.0, 260.0, 70.0),
    });
    assert_eq!(
        tables(find_tables(&edges, &chars, 0.0))[0].confidence,
        CONFIDENCE_CLEAN
    );
    // Centre (101, 35) in the right lower cell, but 7/12 wide and 15/20 high inside: 44%.
    chars[1].bbox = Rect::new(95.0, 25.0, 107.0, 45.0);
    assert_eq!(
        tables(find_tables(&edges, &chars, 0.0))[0].confidence,
        CONFIDENCE_STRADDLING
    );
}

#[test]
fn single_columns_and_textless_grids_are_not_tables() {
    let column = grid(&[0.0, 100.0], &[0.0, 30.0, 60.0]);
    assert!(tables(find_tables(&column, &text("a", 10.0, 10.0), 0.0)).is_empty());
    let empty = grid(&[0.0, 100.0, 200.0], &[0.0, 30.0]);
    assert!(tables(find_tables(&empty, &text(" ", 10.0, 10.0), 0.0)).is_empty());
    assert!(tables(find_tables(&[], &[], 0.0)).is_empty());
}

#[test]
fn tables_are_ordered_top_then_left_and_kept_apart() {
    let mut edges = grid(&[300.0, 350.0, 400.0], &[100.0, 130.0]);
    edges.extend(grid(&[0.0, 50.0, 100.0], &[100.0, 130.0]));
    edges.extend(grid(&[0.0, 50.0, 100.0], &[10.0, 40.0]));
    let mut chars = text("a", 5.0, 110.0);
    chars.extend(text("b", 305.0, 110.0));
    chars.extend(text("c", 5.0, 15.0));
    let found = tables(find_tables(&edges, &chars, 0.0));
    let lefts: Vec<(f64, f64)> = found.iter().map(|t| (t.bbox.y0, t.bbox.x0)).collect();
    assert_eq!(lefts, vec![(10.0, 0.0), (100.0, 0.0), (100.0, 300.0)]);
}

#[test]
fn too_many_intersections_skip_detection() {
    let xs: Vec<f64> = (0..70).map(|i| f64::from(i) * 5.0).collect();
    let ys: Vec<f64> = (0..70).map(|i| f64::from(i) * 5.0).collect();
    assert_eq!(
        find_tables(&grid(&xs, &ys), &[], 0.0),
        Detection::TooComplex
    );
}

#[test]
fn too_many_edge_pairs_skip_detection() {
    let edges: Vec<Edge> = (0..2001)
        .map(|i| v(f64::from(i), 0.0, 10.0))
        .chain((0..2001).map(|i| h(0.0, 10.0, f64::from(i))))
        .collect();
    assert_eq!(find_tables(&edges, &[], 0.0), Detection::TooComplex);
}
