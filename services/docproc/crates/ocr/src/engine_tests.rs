#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::collections::HashSet;
use std::sync::atomic::AtomicUsize;

use docproc_core::ocr::PageStatus;

use super::*;
use crate::{OpenError, RasterDocument, Recognition, RecognizeError, RenderError};

/// Letter pages; page `n` renders as a 2x2 image whose first pixel is `n`.
#[derive(Debug, Default)]
struct FakeRasterizer {
    pages: u32,
    fail_open: bool,
    panic_open: bool,
    huge: HashSet<u32>,
    fail_size: HashSet<u32>,
    fail_render: HashSet<u32>,
    panic_render: HashSet<u32>,
    rendered: Mutex<Vec<u32>>,
}

struct FakeDocument<'a>(&'a FakeRasterizer);

impl RasterDocument for FakeDocument<'_> {
    fn page_count(&self) -> u32 {
        self.0.pages
    }

    fn page_size(&self, page: u32) -> Result<(f32, f32), RenderError> {
        if self.0.fail_size.contains(&page) {
            return Err(RenderError);
        }
        if self.0.huge.contains(&page) {
            return Ok((14_400.0, 14_400.0));
        }
        Ok((612.0, 792.0))
    }

    fn render(&self, page: u32, _width: u32, _height: u32) -> Result<PageImage, RenderError> {
        self.0.rendered.lock().unwrap().push(page);
        if self.0.panic_render.contains(&page) {
            panic!("hostile page");
        }
        if self.0.fail_render.contains(&page) {
            return Err(RenderError);
        }
        Ok(PageImage {
            width: 2,
            height: 2,
            pixels: vec![u8::try_from(page).unwrap(), 0, 0, 0],
        })
    }
}

impl Rasterizer for FakeRasterizer {
    fn open<'a>(&'a self, _pdf: &'a [u8]) -> Result<Box<dyn RasterDocument + 'a>, OpenError> {
        if self.panic_open {
            panic!("hostile document");
        }
        if self.fail_open {
            return Err(OpenError);
        }
        Ok(Box::new(FakeDocument(self)))
    }
}

#[derive(Debug, Default)]
struct FakeRecognizer {
    fail: HashSet<u32>,
    panic: HashSet<u32>,
    slow: HashSet<u32>,
    delay_ms: u64,
    cancel_after: Option<(u32, Arc<AtomicBool>)>,
    running: AtomicUsize,
    peak: AtomicUsize,
}

impl Recognizer for FakeRecognizer {
    fn recognize(
        &self,
        image: &PageImage,
        languages: &str,
        dpi: u32,
    ) -> Result<Recognition, RecognizeError> {
        let page = u32::from(image.pixels[0]);
        let now = self.running.fetch_add(1, Ordering::SeqCst) + 1;
        self.peak.fetch_max(now, Ordering::SeqCst);
        std::thread::sleep(Duration::from_millis(self.delay_ms));
        if self.slow.contains(&page) {
            std::thread::sleep(Duration::from_millis(60));
        }
        self.running.fetch_sub(1, Ordering::SeqCst);
        if let Some((after, flag)) = &self.cancel_after {
            if page == *after {
                flag.store(true, Ordering::SeqCst);
            }
        }
        if self.panic.contains(&page) {
            panic!("tesseract exploded");
        }
        if self.fail.contains(&page) {
            return Err(RecognizeError);
        }
        Ok(Recognition {
            text: format!("  page {page} {languages} {dpi} {}\n", "x".repeat(120)),
            mean_confidence: 90,
        })
    }
}

fn job(pages: &[u32]) -> OcrJob {
    OcrJob {
        pages: pages.to_vec(),
        languages: "eng".into(),
        dpi: 300,
        page_timeout: Duration::from_secs(30),
        max_page_pixels: 40_000_000,
        max_in_flight: 4,
    }
}

fn engine(
    rasterizer: FakeRasterizer,
    recognizer: Arc<FakeRecognizer>,
    threads: usize,
) -> OcrEngine {
    OcrEngine::new(Arc::new(rasterizer), recognizer, threads).unwrap()
}

fn warnings(pages: &[OcrPage]) -> Vec<Option<PageWarning>> {
    pages.iter().map(|p| p.warning).collect()
}

#[test]
fn pages_come_back_in_request_order_with_failures_isolated() {
    let rasterizer = FakeRasterizer {
        pages: 9,
        huge: HashSet::from([2]),
        fail_size: HashSet::from([3]),
        fail_render: HashSet::from([4]),
        panic_render: HashSet::from([5]),
        ..FakeRasterizer::default()
    };
    let recognizer = Arc::new(FakeRecognizer {
        fail: HashSet::from([6]),
        panic: HashSet::from([7]),
        ..FakeRecognizer::default()
    });
    let engine = engine(rasterizer, recognizer, 3);
    let pages = engine.run(
        b"%PDF",
        &job(&[8, 1, 2, 3, 4, 5, 6, 7, 12, 1]),
        &AtomicBool::new(false),
    );
    let numbers: Vec<u32> = pages.iter().map(|p| p.page_number).collect();
    assert_eq!(numbers, vec![8, 1, 2, 3, 4, 5, 6, 7, 12, 1]);
    assert_eq!(
        warnings(&pages),
        vec![
            None,
            None,
            Some(PageWarning::PageTooLarge),
            Some(PageWarning::RenderFailed),
            Some(PageWarning::RenderFailed),
            Some(PageWarning::RenderFailed),
            Some(PageWarning::RecognizeFailed),
            Some(PageWarning::RecognizeFailed),
            Some(PageWarning::PageOutOfRange),
            None,
        ]
    );
    assert_eq!(pages[0].text, format!("page 8 eng 300 {}", "x".repeat(120)));
    assert_eq!(pages[0].status, PageStatus::Completed);
    assert_eq!(pages[0].tesseract_confidence, Some(0.9));
    assert_eq!(pages[2].status, PageStatus::Failed);
    assert_eq!(pages[2].text, "");
}

#[test]
fn unreadable_documents_fail_every_page() {
    for rasterizer in [
        FakeRasterizer {
            fail_open: true,
            ..FakeRasterizer::default()
        },
        FakeRasterizer {
            panic_open: true,
            ..FakeRasterizer::default()
        },
    ] {
        let engine = engine(rasterizer, Arc::new(FakeRecognizer::default()), 1);
        let pages = engine.run(b"%PDF-junk", &job(&[1, 2]), &AtomicBool::new(false));
        assert_eq!(warnings(&pages), vec![Some(PageWarning::PdfOpenFailed); 2]);
    }
    let engine = engine(
        FakeRasterizer::default(),
        Arc::new(FakeRecognizer::default()),
        1,
    );
    // R15-07: a non-PDF (here a ZIP header, as in a DOCX or a zip bomb) never reaches the
    // rasterizer, which would otherwise open anything.
    let pages = engine.run(
        b"PK\x03\x04zip-bomb",
        &job(&[1, 2]),
        &AtomicBool::new(false),
    );
    assert_eq!(warnings(&pages), vec![Some(PageWarning::PdfOpenFailed); 2]);
    assert!(engine
        .run(b"%PDF", &job(&[]), &AtomicBool::new(false))
        .is_empty());
}

#[test]
fn slow_pages_fail_with_page_timeout() {
    let rasterizer = FakeRasterizer {
        pages: 2,
        ..FakeRasterizer::default()
    };
    let recognizer = Arc::new(FakeRecognizer {
        slow: HashSet::from([2]),
        ..FakeRecognizer::default()
    });
    let engine = engine(rasterizer, recognizer, 2);
    let mut slow_job = job(&[1, 2]);
    slow_job.page_timeout = Duration::from_millis(30);
    let pages = engine.run(b"%PDF", &slow_job, &AtomicBool::new(false));
    assert_eq!(warnings(&pages), vec![None, Some(PageWarning::PageTimeout)]);
    assert!(pages[1].duration_ms >= 30);
}

#[test]
fn concurrent_jobs_share_the_pool_and_queue_wait_is_not_page_time() {
    // One pool thread, three one-page jobs at once: the pages run one after another, so the
    // last waits about 200 ms for the thread. Only its 100 ms of recognition count against
    // the 250 ms budget; counting the wait would fail it with `page_timeout`.
    let recognizer = Arc::new(FakeRecognizer {
        delay_ms: 100,
        ..FakeRecognizer::default()
    });
    let rasterizer = FakeRasterizer {
        pages: 1,
        ..FakeRasterizer::default()
    };
    let engine = engine(rasterizer, recognizer.clone(), 1);
    let mut one = job(&[1]);
    one.page_timeout = Duration::from_millis(250);
    let started = Instant::now();
    let results: Vec<Vec<OcrPage>> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..3)
            .map(|_| scope.spawn(|| engine.run(b"%PDF", &one, &AtomicBool::new(false))))
            .collect();
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    });
    // The jobs shared one thread: never two recognitions at once, about 300 ms in all.
    assert_eq!(recognizer.peak.load(Ordering::SeqCst), 1);
    assert!(started.elapsed() >= Duration::from_millis(300));
    for pages in &results {
        assert_eq!(warnings(pages), vec![None]);
        assert!(pages[0].duration_ms < 250, "{}", pages[0].duration_ms);
    }
}

#[test]
fn cancellation_stops_further_pages() {
    let rasterizer = FakeRasterizer {
        pages: 6,
        ..FakeRasterizer::default()
    };
    let engine_before = engine(rasterizer, Arc::new(FakeRecognizer::default()), 2);
    let pages = engine_before.run(b"%PDF", &job(&[1, 2]), &AtomicBool::new(true));
    assert_eq!(warnings(&pages), vec![Some(PageWarning::Cancelled); 2]);

    let flag = Arc::new(AtomicBool::new(false));
    let recognizer = Arc::new(FakeRecognizer {
        cancel_after: Some((1, flag.clone())),
        delay_ms: 5,
        ..FakeRecognizer::default()
    });
    let rasterizer = FakeRasterizer {
        pages: 6,
        ..FakeRasterizer::default()
    };
    let mut serial = job(&[1, 2, 3, 4, 5, 6]);
    serial.max_in_flight = 1;
    let rasterizer = Arc::new(rasterizer);
    let engine = OcrEngine::new(rasterizer.clone(), recognizer, 1).unwrap();
    let pages = engine.run(b"%PDF", &serial, &flag);
    assert_eq!(pages[0].warning, None);
    assert!(pages[1..]
        .iter()
        .all(|p| p.warning == Some(PageWarning::Cancelled)));
    // Page 2 waited for page 1's permit; cancelled meanwhile, it is never rendered.
    assert_eq!(*rasterizer.rendered.lock().unwrap(), vec![1]);
}

#[test]
fn rendered_pages_in_flight_are_bounded() {
    let pages: Vec<u32> = (1..=8).collect();
    for (in_flight, threads, expect_parallel) in [(1, 4, false), (4, 4, true)] {
        let recognizer = Arc::new(FakeRecognizer {
            delay_ms: 20,
            ..FakeRecognizer::default()
        });
        let rasterizer = FakeRasterizer {
            pages: 8,
            ..FakeRasterizer::default()
        };
        let engine = engine(rasterizer, recognizer.clone(), threads);
        let mut bounded = job(&pages);
        bounded.max_in_flight = in_flight;
        let result = engine.run(b"%PDF", &bounded, &AtomicBool::new(false));
        assert!(result.iter().all(|p| p.status == PageStatus::Completed));
        let peak = recognizer.peak.load(Ordering::SeqCst);
        assert!(peak <= in_flight, "peak {peak} over {in_flight}");
        assert_eq!(peak > 1, expect_parallel, "peak {peak}");
    }
}

#[test]
fn in_flight_budget_and_debug() {
    // 1 GiB over 40 Mpx pages at 8 bytes per pixel: three pages.
    assert_eq!(pages_in_flight(1 << 30, 40_000_000, 8), 3);
    assert_eq!(pages_in_flight(1 << 30, 40_000_000, 2), 2);
    assert_eq!(pages_in_flight(1, 40_000_000, 8), 1);
    assert_eq!(pages_in_flight(u64::MAX, 0, 0), 1);
    let engine = engine(
        FakeRasterizer::default(),
        Arc::new(FakeRecognizer::default()),
        0,
    );
    assert_eq!(engine.threads(), 1);
    assert!(format!("{engine:?}").contains("threads: 1"));
    assert_eq!(millis(Duration::from_millis(7)), 7);
}
