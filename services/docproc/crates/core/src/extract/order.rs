//! Reading order of text blocks by recursive XY-cut: split at a vertical whitespace gap
//! (columns) when there is one, else at a horizontal gap (rows), else order top to bottom
//! and left to right.
//!
//! The section text keeps the Python path's content-stream order (the parity reference);
//! the rank is an extra field of the result for consumers that need a layout order.

use super::geometry::Rect;

fn split(ids: &[usize], boxes: &[Rect], vertical: bool) -> Option<(Vec<usize>, Vec<usize>)> {
    let lo = |i: usize| if vertical { boxes[i].x0 } else { boxes[i].y0 };
    let hi = |i: usize| if vertical { boxes[i].x1 } else { boxes[i].y1 };
    let mut sorted = ids.to_vec();
    sorted.sort_by(|a, b| lo(*a).total_cmp(&lo(*b)).then(a.cmp(b)));
    let mut reach = hi(sorted[0]);
    for at in 1..sorted.len() {
        if lo(sorted[at]) > reach {
            let rest = sorted.split_off(at);
            return Some((sorted, rest));
        }
        reach = reach.max(hi(sorted[at]));
    }
    None
}

fn cut(ids: Vec<usize>, boxes: &[Rect], out: &mut Vec<usize>) {
    if ids.len() <= 1 {
        out.extend(ids);
        return;
    }
    if let Some((first, second)) = split(&ids, boxes, true).or_else(|| split(&ids, boxes, false)) {
        cut(first, boxes, out);
        cut(second, boxes, out);
        return;
    }
    let mut rest = ids;
    rest.sort_by(|a, b| {
        boxes[*a]
            .y0
            .total_cmp(&boxes[*b].y0)
            .then(boxes[*a].x0.total_cmp(&boxes[*b].x0))
            .then(a.cmp(b))
    });
    out.extend(rest);
}

/// The reading-order rank (0-based) of each box, in input order.
pub fn reading_order(boxes: &[Rect]) -> Vec<usize> {
    let mut order = Vec::with_capacity(boxes.len());
    cut((0..boxes.len()).collect(), boxes, &mut order);
    let mut rank = vec![0; boxes.len()];
    for (position, id) in order.into_iter().enumerate() {
        rank[id] = position;
    }
    rank
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn title_then_left_column_then_right_column() {
        let boxes = [
            Rect::new(320.0, 90.0, 550.0, 200.0), // right column, first paragraph
            Rect::new(60.0, 40.0, 550.0, 70.0),   // title across both columns
            Rect::new(60.0, 210.0, 290.0, 300.0), // left column, second paragraph
            Rect::new(60.0, 90.0, 290.0, 200.0),  // left column, first paragraph
            Rect::new(320.0, 210.0, 550.0, 320.0),
        ];
        assert_eq!(reading_order(&boxes), vec![3, 0, 2, 1, 4]);
    }

    #[test]
    fn overlapping_boxes_fall_back_to_top_then_left() {
        let boxes = [
            Rect::new(0.0, 10.0, 100.0, 60.0),
            Rect::new(50.0, 0.0, 150.0, 50.0),
        ];
        assert_eq!(reading_order(&boxes), vec![1, 0]);
        assert!(reading_order(&[]).is_empty());
        assert_eq!(reading_order(&[Rect::new(0.0, 0.0, 1.0, 1.0)]), vec![0]);
    }
}
