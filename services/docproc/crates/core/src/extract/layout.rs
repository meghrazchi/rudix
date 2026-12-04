//! Text lines and blocks from glyphs, by MuPDF's structured-text rules (`stext-device.c`),
//! which the Python path reads through `page.get_text("dict")`.
//!
//! Glyphs are taken in content-stream order. Each is compared with the pen position the
//! previous glyph left (origin plus advance), in units of the font size: on the baseline
//! (`|offset| < 0.8`) a small move continues the line, a move of 0.15 to 0.8 adds a space,
//! a larger one starts a new line in the same block; off the baseline by at most 1.5 starts
//! a new line, further starts a new block. Glyphs entirely outside the page are dropped
//! (`TEXT_MEDIABOX_CLIP`).

use super::geometry::{Glyph, PageGeometry, Rect};

const SPACE_DIST: f64 = 0.15;
const SPACE_MAX_DIST: f64 = 0.8;
const BASE_MAX_DIST: f64 = 0.8;
const PARAGRAPH_DIST: f64 = 1.5;

/// One character of a line, with the two boxes the Python path uses.
#[derive(Clone, Debug, PartialEq)]
pub struct TextChar {
    /// The character.
    pub c: char,
    /// The structured-text box (blocks, coverage).
    pub bbox: Rect,
    /// The small-glyph box (table detection).
    pub small: Rect,
}

/// One line.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct TextLine {
    /// Characters in order, synthetic spaces included.
    pub chars: Vec<TextChar>,
    /// Union of the character boxes.
    pub bbox: Option<Rect>,
}

impl TextLine {
    /// The line's text.
    pub fn text(&self) -> String {
        self.chars.iter().map(|c| c.c).collect()
    }

    fn push(&mut self, ch: TextChar) {
        self.bbox = Some(self.bbox.map_or(ch.bbox, |b| b.union(&ch.bbox)));
        self.chars.push(ch);
    }
}

/// One block (paragraph).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct TextBlock {
    /// Lines in order.
    pub lines: Vec<TextLine>,
}

impl TextBlock {
    /// Union of the line boxes.
    pub fn bbox(&self) -> Option<Rect> {
        self.lines
            .iter()
            .filter_map(|line| line.bbox)
            .reduce(|a, b| a.union(&b))
    }

    /// The block text as `get_text("blocks")` gives it: every line ends in a newline.
    pub fn text(&self) -> String {
        let mut text = String::new();
        for line in &self.lines {
            let line_text = line.text();
            text.push_str(&line_text);
            if !line_text.ends_with('\n') {
                text.push('\n');
            }
        }
        text
    }
}

fn outside(bbox: &Rect, page: &Rect) -> bool {
    bbox.x1 < page.x0 || bbox.x0 > page.x1 || bbox.y1 < page.y0 || bbox.y0 > page.y1
}

enum Step {
    Same { space: bool },
    Line,
    Block,
}

fn step(glyph: &Glyph, pen: (f64, f64), last: char) -> Step {
    let size = if glyph.size() > 0.0 {
        glyph.size()
    } else {
        1.0
    };
    let spacing = (glyph.x() - pen.0) / size;
    let base_offset = (glyph.y() - pen.1) / size;
    if base_offset.abs() < BASE_MAX_DIST {
        if spacing.abs() < SPACE_DIST || (spacing < 0.0 && spacing > -SPACE_MAX_DIST) {
            Step::Same { space: false }
        } else if spacing > SPACE_DIST && spacing < SPACE_MAX_DIST {
            Step::Same { space: last != ' ' }
        } else {
            Step::Line
        }
    } else if base_offset.abs() <= PARAGRAPH_DIST {
        Step::Line
    } else {
        Step::Block
    }
}

/// The page's text blocks, in creation order (no sorting, as `TEXTFLAGS_BLOCKS`).
pub fn build_blocks(page: &PageGeometry) -> Vec<TextBlock> {
    let page_rect = page.rect();
    let mut blocks: Vec<TextBlock> = Vec::new();
    let mut pen: Option<(f64, f64)> = None;
    let mut last = ' ';
    for glyph in &page.glyphs {
        let bbox = glyph.text_box();
        if outside(&bbox, &page_rect) {
            continue;
        }
        let decision = match pen {
            None => Step::Block,
            Some(pen) => step(glyph, pen, last),
        };
        match decision {
            Step::Block => blocks.push(TextBlock {
                lines: vec![TextLine::default()],
            }),
            Step::Line => {
                if let Some(block) = blocks.last_mut() {
                    block.lines.push(TextLine::default());
                }
            }
            Step::Same { .. } => {}
        }
        let Some(line) = blocks.last_mut().and_then(|b| b.lines.last_mut()) else {
            continue;
        };
        if let (Step::Same { space: true }, Some((pen_x, _))) = (&decision, pen) {
            let space = Rect::new(pen_x, bbox.y0, glyph.x(), bbox.y1);
            line.push(TextChar {
                c: ' ',
                bbox: space,
                small: glyph.small_box(pen_x, glyph.x()),
            });
        }
        line.push(TextChar {
            c: glyph.ch(),
            bbox,
            small: glyph.small_box(bbox.x0, bbox.x1),
        });
        pen = Some((glyph.x() + glyph.advance(), glyph.y()));
        last = glyph.ch();
    }
    blocks
}

#[cfg(test)]
#[path = "layout_tests.rs"]
mod tests;
