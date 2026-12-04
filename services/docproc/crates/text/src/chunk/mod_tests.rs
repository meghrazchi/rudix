use super::*;
use crate::tokenizer::Tokenizer;

fn page(number: i64, text: &str) -> InputPage {
    InputPage {
        page_number: number,
        text: text.to_string(),
    }
}

fn options(strategy: Strategy, size: usize, overlap: usize) -> Option<ChunkOptions> {
    Tokenizer::named("cl100k_base").map(|t| ChunkOptions::new(strategy, size, overlap, 2, t))
}

#[test]
fn strategies_round_trip_their_names() {
    for strategy in Strategy::ALL {
        assert_eq!(Strategy::parse(strategy.as_str()), Some(strategy));
    }
    assert_eq!(Strategy::parse("hierarchical"), None);
}

#[test]
fn dominant_page_prefers_most_tokens_then_earliest() {
    assert_eq!(dominant_page(&[]), None);
    assert_eq!(dominant_page(&[(2, 0), (1, 0), (2, 0)]), Some(2));
    assert_eq!(dominant_page(&[(3, 0), (1, 0)]), Some(1));
}

#[test]
fn every_strategy_chunks_and_skips_empty_input() {
    let pages = [
        page(2, "Second page. It has two sentences."),
        page(1, "# Heading\n\nFirst page text with some words in it."),
        page(3, "   "),
    ];
    for strategy in Strategy::ALL {
        let Some(options) = options(strategy, 8, 2) else {
            return;
        };
        let chunks = chunk_pages(&pages, &options);
        assert!(!chunks.is_empty(), "{}", strategy.as_str());
        for (index, chunk) in chunks.iter().enumerate() {
            assert_eq!(chunk.chunk_index, count(index));
            assert!(chunk.token_count > 0);
        }
        assert!(chunk_pages(&[page(1, " \n ")], &options).is_empty());
        assert!(chunk_pages(&[], &options).is_empty());
    }
}
