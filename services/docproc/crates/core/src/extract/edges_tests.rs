use super::*;
use crate::extract::geometry::{Glyph, PathShape};
use crate::extract::layout::build_blocks;

fn pt(x: f64, y: f64) -> Point {
    Point { x, y }
}

fn line_path(a: Point, b: Point) -> PathShape {
    PathShape {
        rect: Rect::new(a.x.min(b.x), a.y.min(b.y), a.x.max(b.x), a.y.max(b.y)),
        closed: false,
        items: vec![PathItem::Line { a, b }],
    }
}

fn page(paths: Vec<PathShape>, glyphs: Vec<Glyph>) -> PageGeometry {
    PageGeometry {
        width: 600.0,
        height: 800.0,
        paths,
        glyphs,
        ..PageGeometry::default()
    }
}

#[test]
fn lines_become_oriented_edges_and_slanted_lines_are_dropped() {
    let geometry = page(
        vec![
            line_path(pt(10.0, 20.0), pt(110.0, 20.0)),
            line_path(pt(10.0, 20.0), pt(10.0, 80.0)),
            line_path(pt(10.0, 20.0), pt(60.0, 70.0)),
            // Almost horizontal: accepted as "parallel", but top != bottom makes it vertical.
            line_path(pt(10.0, 30.0), pt(110.0, 31.0)),
            // Outside the page and a point: nothing.
            line_path(pt(700.0, 10.0), pt(800.0, 10.0)),
            line_path(pt(5.0, 5.0), pt(5.0, 5.0)),
        ],
        Vec::new(),
    );
    let raw = raw_edges(&geometry, &[]).unwrap_or_default();
    let orientations: Vec<Orientation> = raw.iter().map(|e| e.orientation).collect();
    assert_eq!(
        orientations,
        vec![Orientation::H, Orientation::V, Orientation::V]
    );
}

#[test]
fn edges_are_clipped_to_the_page() {
    let geometry = page(
        vec![line_path(pt(-50.0, 20.0), pt(650.0, 20.0))],
        Vec::new(),
    );
    let raw = raw_edges(&geometry, &[]).unwrap_or_default();
    assert_eq!((raw[0].x0, raw[0].x1), (0.0, 600.0));
}

#[test]
fn rectangles_split_into_four_edges_or_simulate_a_line() {
    let rect = |r: Rect| PathShape {
        rect: r,
        closed: false,
        items: vec![PathItem::Rect { r }],
    };
    let geometry = page(
        vec![
            rect(Rect::new(10.0, 10.0, 110.0, 40.0)),
            rect(Rect::new(10.0, 50.0, 12.0, 150.0)), // thin: vertical line
            rect(Rect::new(10.0, 200.0, 110.0, 201.0)), // thin: horizontal line
        ],
        Vec::new(),
    );
    let raw = raw_edges(&geometry, &[]).unwrap_or_default();
    assert_eq!(raw.len(), 6);
    assert_eq!((raw[4].x0, raw[4].orientation), (11.0, Orientation::V));
    assert_eq!((raw[5].top, raw[5].orientation), (200.5, Orientation::H));
}

#[test]
fn closed_paths_and_quads_add_their_closing_lines() {
    let closed = PathShape {
        rect: Rect::new(10.0, 10.0, 50.0, 50.0),
        closed: true,
        items: vec![
            PathItem::Line {
                a: pt(10.0, 10.0),
                b: pt(50.0, 10.0),
            },
            PathItem::Line {
                a: pt(50.0, 10.0),
                b: pt(50.0, 50.0),
            },
            PathItem::Line {
                a: pt(50.0, 50.0),
                b: pt(10.0, 50.0),
            },
        ],
    };
    let quad = PathShape {
        rect: Rect::new(100.0, 100.0, 200.0, 150.0),
        closed: false,
        items: vec![
            PathItem::Quad {
                q: [
                    pt(100.0, 100.0),
                    pt(200.0, 100.0),
                    pt(100.0, 150.0),
                    pt(200.0, 150.0),
                ],
            },
            PathItem::Curve,
        ],
    };
    let raw = raw_edges(&page(vec![closed, quad], Vec::new()), &[]).unwrap_or_default();
    assert_eq!(raw.len(), 8);
}

#[test]
fn graphic_clusters_with_text_add_border_edges() {
    let glyphs = vec![Glyph('A', 30.0, 30.0, 5.0, 10.0, 1.0, -0.25)];
    let blocks = build_blocks(&page(Vec::new(), glyphs.clone()));
    let chars = table_chars(&blocks);
    // A curve-only path (no edges of its own) whose box holds the character, in the
    // flipped coordinates PyMuPDF compares (y between 770 and 780 on an 800 pt page).
    let cluster = PathShape {
        rect: Rect::new(20.0, 760.0, 60.0, 790.0),
        closed: false,
        items: vec![PathItem::Curve],
    };
    let neighbour = PathShape {
        rect: Rect::new(61.0, 762.0, 90.0, 780.0),
        closed: false,
        items: vec![PathItem::Curve],
    };
    let far = PathShape {
        rect: Rect::new(300.0, 300.0, 320.0, 320.0),
        closed: false,
        items: vec![PathItem::Curve],
    };
    let geometry = page(vec![cluster, neighbour.clone(), neighbour, far], glyphs);
    let raw = raw_edges(&geometry, &chars).unwrap_or_default();
    assert_eq!(raw.len(), 4);
    assert_eq!((raw[0].x0, raw[0].x1, raw[0].top), (20.0, 90.0, 760.0));
}

#[test]
fn merging_snaps_joins_and_drops_short_edges() {
    let h = |x0: f64, x1: f64, y: f64| Edge {
        x0,
        top: y,
        x1,
        bottom: y,
        orientation: Orientation::H,
    };
    let v = |x: f64, y0: f64, y1: f64| Edge {
        x0: x,
        top: y0,
        x1: x,
        bottom: y1,
        orientation: Orientation::V,
    };
    let raw = vec![
        h(0.0, 50.0, 10.0),
        h(52.0, 100.0, 11.0), // snaps to 11 with the others and joins (gap 2 <= 3)
        h(200.0, 202.0, 12.0), // a separate piece after joining, shorter than 3: dropped
        h(0.0, 0.5, 300.0),   // shorter than 1: dropped before merging
        v(5.0, 0.0, 40.0),
        v(6.0, 45.0, 90.0), // snaps to 5.5, joins (gap 5 > 3: separate)
    ];
    let merged = table_edges(&raw);
    let summary: Vec<(f64, f64, f64, f64)> = merged
        .iter()
        .map(|e| (e.x0, e.top, e.x1, e.bottom))
        .collect();
    assert_eq!(
        summary,
        vec![
            (0.0, 11.0, 100.0, 11.0),
            (5.5, 0.0, 5.5, 40.0),
            (5.5, 45.0, 5.5, 90.0),
        ]
    );
    assert_eq!(merged[0].key()[1], 11.0_f64.to_bits());
}

#[test]
fn clustering_chains_by_the_previous_value() {
    assert_eq!(
        cluster_indexes(&[1.0, 3.5, 6.0, 20.0, 3.5], 3.0),
        vec![0, 0, 0, 1, 0]
    );
    let groups = cluster_groups(&[5.0, 1.0, 30.0, 2.0], |v| *v, 3.0);
    assert_eq!(groups, vec![vec![5.0, 1.0, 2.0], vec![30.0]]);
    assert!(cluster_groups::<f64>(&[], |v| *v, 3.0).is_empty());
}

#[test]
fn too_many_path_boxes_is_too_complex() {
    let paths: Vec<PathShape> = (0..=MAX_PATH_BOXES)
        .map(|i| line_path(pt(i as f64 * 0.1, 1.0), pt(i as f64 * 0.1, 2.0)))
        .collect();
    assert_eq!(raw_edges(&page(paths, Vec::new()), &[]), None);
}
