#![allow(clippy::panic)]
use super::*;
use std::sync::Mutex;

use docproc_core::extract::geometry::Glyph;

use crate::PdfPages;

/// A document of `pages` pages; page text is `"page <n> ..."`. Pages listed in `broken`
/// fail to read, pages in `panics` panic while read.
#[derive(Debug, Default)]
struct FakeSource {
    pages: u32,
    broken: Vec<u32>,
    panics: Vec<u32>,
    open: Option<OpenError>,
    /// Pages read so far, in order.
    reads: Mutex<Vec<u32>>,
    /// Set the cancel flag after this many reads.
    cancel_after: Option<(usize, Arc<AtomicBool>)>,
}

struct FakePages<'a>(&'a FakeSource);

fn text_page(number: u32) -> PageGeometry {
    let text = format!("page {number} has enough text to need no OCR at all");
    PageGeometry {
        width: 612.0,
        height: 792.0,
        glyphs: text
            .chars()
            .enumerate()
            .map(|(i, c)| Glyph(c, 72.0 + 5.0 * i as f64, 100.0, 5.0, 10.0, 1.0, -0.25))
            .collect(),
        ..PageGeometry::default()
    }
}

impl PdfPages for FakePages<'_> {
    fn page_count(&self) -> u32 {
        self.0.pages
    }

    fn geometry(&self, page_number: u32) -> Result<PageGeometry, PageError> {
        let mut reads = self
            .0
            .reads
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        reads.push(page_number);
        if let Some((after, flag)) = &self.0.cancel_after {
            if reads.len() >= *after {
                flag.store(true, Ordering::SeqCst);
            }
        }
        drop(reads);
        if self.0.panics.contains(&page_number) {
            panic!("reader panic");
        }
        if self.0.broken.contains(&page_number) {
            return Err(PageError);
        }
        Ok(text_page(page_number))
    }
}

impl PdfSource for FakeSource {
    fn open<'a>(&'a self, _pdf: &'a [u8]) -> Result<Box<dyn PdfPages + 'a>, OpenError> {
        match self.open {
            Some(error) => Err(error),
            None => Ok(Box::new(FakePages(self))),
        }
    }
}

fn job(max_pages: u32) -> ExtractJob {
    ExtractJob {
        max_pages,
        requested_max_pages: max_pages,
        page: PageOptions {
            min_chars_per_page: 30,
            tables: true,
            images: true,
            whitespace_tables: false,
        },
    }
}

fn engine(source: Arc<FakeSource>, threads: usize) -> ExtractEngine {
    ExtractEngine::new(source, threads).unwrap_or_else(|_| unreachable!("pool"))
}

#[test]
fn pages_come_back_in_order_from_the_pool() {
    let source = Arc::new(FakeSource {
        pages: 9,
        ..FakeSource::default()
    });
    let engine = engine(source.clone(), 3);
    assert_eq!(engine.threads(), 3);
    assert!(format!("{engine:?}").contains("threads: 3"));
    let run = engine
        .run(b"%PDF", &job(100), &AtomicBool::new(false))
        .unwrap_or_else(|_| unreachable!());
    assert_eq!(run.page_count, 9);
    let numbers: Vec<u32> = run.pages.iter().map(|p| p.page_number).collect();
    assert_eq!(numbers, (1..=9).collect::<Vec<_>>());
    assert!(run.pages[4].text_blocks[0].text.starts_with("page 5 "));
    assert!(!run.pages[4].requires_ocr);
}

#[test]
fn the_page_limit_stops_reading() {
    let source = Arc::new(FakeSource {
        pages: 9,
        ..FakeSource::default()
    });
    let run = engine(source.clone(), 1)
        .run(b"%PDF", &job(4), &AtomicBool::new(false))
        .unwrap_or_else(|_| unreachable!());
    assert_eq!((run.page_count, run.pages.len()), (9, 4));
    let reads = source.reads.lock().map(|r| r.clone()).unwrap_or_default();
    assert_eq!(reads, vec![1, 2, 3, 4]);
}

#[test]
fn a_document_over_the_service_limit_is_not_read() {
    let source = Arc::new(FakeSource {
        pages: 9,
        ..FakeSource::default()
    });
    let limited = ExtractJob {
        requested_max_pages: 500,
        ..job(4)
    };
    let run = engine(source.clone(), 1)
        .run(b"%PDF", &limited, &AtomicBool::new(false))
        .unwrap_or_else(|_| unreachable!());
    assert_eq!((run.page_count, run.pages.len()), (9, 0));
    assert_eq!(source.reads.lock().map(|r| r.len()).unwrap_or(1), 0);
    // A document within the service limit is read as usual.
    let short = Arc::new(FakeSource {
        pages: 3,
        ..FakeSource::default()
    });
    let run = engine(short, 1)
        .run(b"%PDF", &limited, &AtomicBool::new(false))
        .unwrap_or_else(|_| unreachable!());
    assert_eq!(run.pages.len(), 3);
}

#[test]
fn unreadable_and_panicking_pages_fail_alone() {
    let source = Arc::new(FakeSource {
        pages: 4,
        broken: vec![2],
        panics: vec![3],
        ..FakeSource::default()
    });
    let run = engine(source, 2)
        .run(b"%PDF", &job(100), &AtomicBool::new(false))
        .unwrap_or_else(|_| unreachable!());
    let warnings: Vec<Option<&str>> = run.pages.iter().map(|p| p.warning.as_deref()).collect();
    assert_eq!(
        warnings,
        vec![None, Some(PAGE_READ_FAILED), Some(PAGE_READ_FAILED), None]
    );
    assert!(run.pages[1].requires_ocr);
}

#[test]
fn the_page_wrapper_maps_read_errors() {
    let page = analyze(7, Err(PageError), &job(1).page);
    assert_eq!(page.warning.as_deref(), Some(PAGE_READ_FAILED));
    let ok = analyze(7, Ok(text_page(7)), &job(1).page);
    assert_eq!(ok.warning, None);
}

#[test]
fn open_errors_are_returned() {
    for error in [OpenError::Encrypted, OpenError::Malformed] {
        let source = Arc::new(FakeSource {
            open: Some(error),
            ..FakeSource::default()
        });
        assert_eq!(
            engine(source, 1)
                .run(b"%PDF", &job(1), &AtomicBool::new(false))
                .err(),
            Some(error)
        );
    }
    // R15-07: a non-PDF (a ZIP header, as in a DOCX or a zip bomb) never reaches the source,
    // which would otherwise open anything.
    let source = Arc::new(FakeSource::default());
    assert_eq!(
        engine(source, 1)
            .run(b"PK\x03\x04zip-bomb", &job(1), &AtomicBool::new(false))
            .err(),
        Some(OpenError::Malformed)
    );
}

#[test]
fn cancellation_stops_before_the_next_batch() {
    let flag = Arc::new(AtomicBool::new(false));
    let source = Arc::new(FakeSource {
        pages: 10,
        cancel_after: Some((1, flag.clone())),
        ..FakeSource::default()
    });
    // One thread: batches of two pages.
    let run = engine(source.clone(), 1)
        .run(b"%PDF", &job(100), &flag)
        .unwrap_or_else(|_| unreachable!());
    assert_eq!(run.pages.len(), 10);
    assert_eq!(run.pages[1].warning, None);
    assert!(run.pages[2..]
        .iter()
        .all(|p| p.warning.as_deref() == Some(CANCELLED)));
    let reads = source.reads.lock().map(|r| r.len()).unwrap_or_default();
    assert_eq!(reads, 2);
    let empty = Arc::new(FakeSource::default());
    let run = engine(empty, 1)
        .run(b"%PDF", &job(100), &AtomicBool::new(false))
        .unwrap_or_else(|_| unreachable!());
    assert!(run.pages.is_empty());
}
