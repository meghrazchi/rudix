use super::*;
use crate::extract::geometry::{Glyph, PathItem, PathShape};

fn run(text: &str, x: f64, y: f64, size: f64) -> Vec<Glyph> {
    let advance = size * 0.5;
    text.chars()
        .enumerate()
        .map(|(i, c)| Glyph(c, x + advance * i as f64, y, advance, size, 1.0, -0.25))
        .collect()
}

fn rect_path(r: Rect) -> PathShape {
    PathShape {
        rect: r,
        closed: false,
        items: vec![PathItem::Rect { r }],
    }
}

fn options() -> PageOptions {
    PageOptions {
        min_chars_per_page: 30,
        tables: true,
        images: true,
        whitespace_tables: false,
    }
}

/// A title, a ruled 2 x 2 table, and a paragraph.
fn table_page() -> PageGeometry {
    let mut glyphs = run("Report title", 72.0, 60.0, 14.0);
    for (r, row) in [["Region", "Orders"], ["North", "48"]].iter().enumerate() {
        for (c, cell) in row.iter().enumerate() {
            glyphs.extend(run(
                cell,
                78.0 + 110.0 * c as f64,
                118.0 + 28.0 * r as f64,
                10.0,
            ));
        }
    }
    glyphs.extend(run("Closing paragraph text.", 72.0, 220.0, 11.0));
    let mut paths = Vec::new();
    for r in 0..2 {
        for c in 0..2 {
            let x = 72.0 + 110.0 * f64::from(c);
            let y = 100.0 + 28.0 * f64::from(r);
            paths.push(rect_path(Rect::new(x, y, x + 110.0, y + 28.0)));
        }
    }
    PageGeometry {
        width: 612.0,
        height: 792.0,
        glyphs,
        paths,
        ..PageGeometry::default()
    }
}

#[test]
fn tables_replace_the_text_they_cover() {
    let page = analyze_page(1, &table_page(), &options());
    let texts: Vec<&str> = page.text_blocks.iter().map(|b| b.text.as_str()).collect();
    assert_eq!(texts, vec!["Report title", "Closing paragraph text."]);
    assert_eq!(page.tables.len(), 1);
    let table = &page.tables[0];
    assert_eq!(
        table.rows,
        vec![vec!["Region", "Orders"], vec!["North", "48"]]
    );
    assert_eq!(
        table.markdown,
        "| Region | Orders |\n| --- | --- |\n| North | 48 |"
    );
    assert_eq!(
        (table.row_count, table.col_count, table.table_index),
        (2, 2, 0)
    );
    assert_eq!(table.bbox, [72.0, 100.0, 292.0, 156.0]);
    assert_eq!(table.detector, Detector::Ruled);
    assert!(page.route.is_empty());
    // 12 + 23 block characters, 6 + 6 + 5 + 2 cell characters.
    assert_eq!(page.char_count, 54);
    assert!(!page.requires_ocr);
    assert_eq!(
        page.section_text(),
        "Report title\n\nClosing paragraph text.\n\n\
         | Region | Orders |\n| --- | --- |\n| North | 48 |"
    );
    assert_eq!(page.text_blocks[1].reading_order, 1);
}

#[test]
fn without_tables_the_cells_stay_text() {
    let page = analyze_page(
        1,
        &table_page(),
        &PageOptions {
            tables: false,
            ..options()
        },
    );
    assert!(page.tables.is_empty());
    let texts: Vec<&str> = page.text_blocks.iter().map(|b| b.text.as_str()).collect();
    // Each table row is a block of its own (2.8 em between rows), cells are its lines.
    assert_eq!(
        texts,
        vec![
            "Report title",
            "Region\nOrders",
            "North\n48",
            "Closing paragraph text."
        ]
    );
}

#[test]
fn images_coverage_and_ocr_need() {
    let geometry = PageGeometry {
        width: 100.0,
        height: 100.0,
        images: vec![
            Some(Rect::new(0.0, 0.0, 50.0, 100.0)),
            None,
            Some(Rect::new(5.0, 5.0, 5.0, 9.0)),
        ],
        ..PageGeometry::default()
    };
    let page = analyze_page(3, &geometry, &options());
    assert_eq!(page.images.len(), 3);
    assert_eq!(page.images[1].bbox, None);
    assert_eq!(page.images[2].bbox, None);
    assert_eq!(page.image_coverage_ratio, 0.5);
    assert!(page.requires_ocr);
    assert_eq!(
        page.section_text(),
        "[Image on page 3]\n\n[Image on page 3]\n\n[Image on page 3]"
    );
    let without = analyze_page(
        3,
        &geometry,
        &PageOptions {
            images: false,
            ..options()
        },
    );
    assert!(without.images.is_empty());
    assert_eq!(without.image_coverage_ratio, 0.0);
}

#[test]
fn an_empty_page_has_safe_ratios() {
    let page = analyze_page(1, &PageGeometry::default(), &options());
    assert_eq!(page.text_coverage_ratio, 0.0);
    assert_eq!(page.section_text(), "");
    let failed = Page::failed(4, "page_read_failed");
    assert!(failed.requires_ocr);
    assert_eq!(failed.warning.as_deref(), Some("page_read_failed"));
}

#[test]
fn rotation_and_merged_cells_route_to_python() {
    let mut geometry = table_page();
    geometry.rotation = 90;
    assert_eq!(
        analyze_page(1, &geometry, &options()).route,
        vec![RouteReason::RotatedPage]
    );
    let mut merged = table_page();
    // A header cell spanning both columns.
    merged.paths.drain(0..2);
    merged
        .paths
        .push(rect_path(Rect::new(72.0, 100.0, 292.0, 128.0)));
    let page = analyze_page(1, &merged, &options());
    assert_eq!(page.route, vec![RouteReason::TableLowConfidence]);
    assert_eq!(page.tables[0].rows[0], vec!["Region Orders", ""]);
    assert_eq!(
        RouteReason::TableLowConfidence.as_str(),
        "table_low_confidence"
    );
    assert_eq!(RouteReason::RotatedPage.as_str(), "rotated_page");
    let mut partial = table_page();
    partial.route = vec![RouteReason::FormContent, RouteReason::PageTooComplex];
    assert_eq!(analyze_page(1, &partial, &options()).route, partial.route);
    assert_eq!(RouteReason::FormContent.as_str(), "form_content");
    assert_eq!(RouteReason::PageTooComplex.as_str(), "page_too_complex");
    assert_eq!(Detector::Ruled.as_str(), "ruled");
    assert_eq!(Detector::Whitespace.as_str(), "whitespace");
}

#[test]
fn complex_vector_pages_route_to_python() {
    let mut geometry = table_page();
    for i in 0..=crate::extract::edges::MAX_PATH_BOXES {
        let x = i as f64 * 0.01;
        geometry
            .paths
            .push(rect_path(Rect::new(x, 700.0, x + 0.005, 701.0)));
    }
    let page = analyze_page(1, &geometry, &options());
    assert_eq!(page.route, vec![RouteReason::TableTooComplex]);
    assert!(page.tables.is_empty());
    assert_eq!(RouteReason::TableTooComplex.as_str(), "table_too_complex");
}

#[test]
fn whitespace_grids_are_counted_and_emitted_only_on_request() {
    let mut glyphs = Vec::new();
    for (r, row) in [["Item", "Qty"], ["Bolt", "12"], ["Nut", "7"]]
        .iter()
        .enumerate()
    {
        for (c, cell) in row.iter().enumerate() {
            glyphs.extend(run(
                cell,
                72.0 + 128.0 * c as f64,
                100.0 + 14.0 * r as f64,
                10.0,
            ));
        }
    }
    let geometry = PageGeometry {
        width: 612.0,
        height: 792.0,
        glyphs,
        ..PageGeometry::default()
    };
    let plain = analyze_page(1, &geometry, &options());
    assert_eq!((plain.whitespace_candidates, plain.tables.len()), (1, 0));
    let asked = analyze_page(
        1,
        &geometry,
        &PageOptions {
            whitespace_tables: true,
            ..options()
        },
    );
    assert_eq!(asked.tables.len(), 1);
    assert_eq!(asked.tables[0].detector, Detector::Whitespace);
    assert!(asked.text_blocks.is_empty());
    assert!(asked.route.is_empty());
}

#[test]
fn markdown_pads_short_rows() {
    let rows = vec![
        vec!["a".to_string(), " b ".to_string()],
        vec!["c".to_string()],
    ];
    assert_eq!(
        rows_to_markdown(&rows),
        "| a | b |\n| --- | --- |\n| c |  |"
    );
    assert_eq!(rows_to_markdown(&[]), "");
    assert_eq!(rows_to_markdown(&[Vec::new()]), "");
}
