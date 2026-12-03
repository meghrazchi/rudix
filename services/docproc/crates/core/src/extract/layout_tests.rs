use super::*;

/// A run of glyphs of `text`, each `advance` wide, starting at `x` on baseline `y`.
pub(crate) fn run(text: &str, x: f64, y: f64, size: f64) -> Vec<Glyph> {
    let advance = size * 0.5;
    text.chars()
        .enumerate()
        .map(|(i, c)| Glyph(c, x + advance * i as f64, y, advance, size, 1.0, -0.25))
        .collect()
}

fn page(glyphs: Vec<Glyph>) -> PageGeometry {
    PageGeometry {
        width: 600.0,
        height: 800.0,
        glyphs,
        ..PageGeometry::default()
    }
}

fn texts(blocks: &[TextBlock]) -> Vec<String> {
    blocks.iter().map(TextBlock::text).collect()
}

#[test]
fn a_run_is_one_line() {
    let blocks = build_blocks(&page(run("Hello", 72.0, 100.0, 10.0)));
    assert_eq!(texts(&blocks), vec!["Hello\n"]);
    let bbox = blocks[0].bbox().unwrap_or(Rect::new(0.0, 0.0, 0.0, 0.0));
    assert_eq!(bbox, Rect::new(72.0, 90.0, 97.0, 102.5));
}

#[test]
fn small_gaps_add_one_space_and_large_gaps_start_a_line() {
    let mut glyphs = run("ab", 72.0, 100.0, 10.0);
    // Pen at 82; a gap of 3 points (0.3 em) adds a space.
    glyphs.extend(run("cd", 85.0, 100.0, 10.0));
    // A gap of 50 points (5 em) is a new line in the same block (a table column).
    glyphs.extend(run("ef", 145.0, 100.0, 10.0));
    let blocks = build_blocks(&page(glyphs));
    assert_eq!(texts(&blocks), vec!["ab cd\nef\n"]);
    assert_eq!(blocks[0].lines[0].chars[2].c, ' ');
}

#[test]
fn no_space_after_a_real_space_and_backward_jitter_is_ignored() {
    let mut glyphs = run("a ", 72.0, 100.0, 10.0);
    glyphs.extend(run("b", 85.0, 100.0, 10.0));
    glyphs.extend(run("c", 88.0, 100.0, 10.0)); // 0.2 em backwards
    let blocks = build_blocks(&page(glyphs));
    assert_eq!(texts(&blocks), vec!["a bc\n"]);
}

#[test]
fn line_spacing_decides_between_line_and_block() {
    let mut glyphs = run("one", 72.0, 100.0, 10.0);
    glyphs.extend(run("two", 72.0, 114.0, 10.0)); // 1.4 em down: same block
    glyphs.extend(run("three", 72.0, 140.0, 10.0)); // 2.6 em down: new block
    let blocks = build_blocks(&page(glyphs));
    assert_eq!(texts(&blocks), vec!["one\ntwo\n", "three\n"]);
}

#[test]
fn glyphs_outside_the_page_are_dropped() {
    let mut glyphs = run("in", 72.0, 100.0, 10.0);
    glyphs.extend(run("out", 900.0, 100.0, 10.0));
    glyphs.extend(run("up", 72.0, -50.0, 10.0));
    let blocks = build_blocks(&page(glyphs));
    assert_eq!(texts(&blocks), vec!["in\n"]);
}

#[test]
fn zero_size_glyphs_do_not_divide_by_zero_and_newlines_are_kept() {
    let glyphs = vec![
        Glyph('a', 10.0, 10.0, 1.0, 0.0, 1.0, -0.2),
        Glyph('b', 11.0, 10.0, 1.0, 0.0, 1.0, -0.2),
        Glyph('\n', 12.0, 10.0, 0.0, 0.0, 1.0, -0.2),
    ];
    let blocks = build_blocks(&page(glyphs));
    assert_eq!(texts(&blocks), vec!["ab\n"]);
    assert!(build_blocks(&page(Vec::new())).is_empty());
    assert_eq!(TextBlock::default().bbox(), None);
}
