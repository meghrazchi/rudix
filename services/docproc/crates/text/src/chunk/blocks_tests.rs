use super::*;

fn kinds(text: &str) -> Vec<(&'static str, String, Option<usize>)> {
    parse_blocks(1, text)
        .into_iter()
        .map(|b| (b.block_type, b.text, b.heading_level))
        .collect()
}

#[test]
fn parses_every_block_kind() {
    let text = "# Title #\nIntro line\n\nSETTINGS\n- one\n- two\n  more\nafter\n\n\
                | a | b |\n| 1 | 2 |\nplain\n```py\ncode\n```\nUnder\n====\nSub\n---\n1. first";
    assert_eq!(
        kinds(text),
        vec![
            (HEADING, "Title".to_string(), Some(1)),
            (PARAGRAPH, "Intro line".to_string(), None),
            (HEADING, "SETTINGS".to_string(), Some(2)),
            (LIST, "- one\n- two\n  more".to_string(), None),
            (PARAGRAPH, "after".to_string(), None),
            (TABLE, "| a | b |\n| 1 | 2 |".to_string(), None),
            (PARAGRAPH, "plain".to_string(), None),
            (CODE, "```py\ncode\n```".to_string(), None),
            (HEADING, "Under".to_string(), Some(1)),
            (HEADING, "Sub".to_string(), Some(2)),
            (LIST, "1. first".to_string(), None),
        ]
    );
}

#[test]
fn unterminated_states_flush_at_the_end() {
    assert_eq!(kinds("```\nx"), vec![(CODE, "```\nx".to_string(), None)]);
    assert_eq!(kinds("a | b"), vec![(TABLE, "a | b".to_string(), None)]);
    assert_eq!(
        kinds("text\n\n"),
        vec![(PARAGRAPH, "text".to_string(), None)]
    );
    assert!(kinds("").is_empty());
}

#[test]
fn tracks_heading_paths() {
    let mut tracker = SectionTracker::default();
    assert_eq!(tracker.path(), "");
    tracker.update(1, " Policy ");
    tracker.update(2, "Leave");
    tracker.update(3, "Annual");
    assert_eq!(tracker.path(), "Policy > Leave > Annual");
    tracker.update(2, "Sick");
    assert_eq!(tracker.path(), "Policy > Sick");
}

#[test]
fn dominant_type_follows_priority() {
    let block = |kind: &'static str| Block {
        page_number: 1,
        text: String::new(),
        block_type: kind,
        heading_level: None,
    };
    assert_eq!(dominant_block_type(&[block(PARAGRAPH)]), PARAGRAPH);
    assert_eq!(dominant_block_type(&[block(HEADING), block(LIST)]), LIST);
    assert_eq!(dominant_block_type(&[block(TABLE), block(CODE)]), CODE);
}
