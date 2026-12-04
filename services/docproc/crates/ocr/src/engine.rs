//! The page pipeline: one thread renders pages in request order (PDFium is not thread
//! safe), the pool recognizes them in parallel, and a bounded number of rendered pages is in
//! flight at once so memory stays within the job budget.
//!
//! Limits: a page whose raster would exceed `max_page_pixels` is never rendered
//! (`page_too_large`). A page whose rendering and recognition took longer than
//! `page_timeout` is failed (`page_timeout`): Tesseract offers no safe cancellation through
//! the bindings, so the budget is checked when the page returns, and the request timeout
//! bounds the job as a whole. The budget (and the page's `duration_ms`) counts rendering
//! and recognition only, not the time a rendered page waits for a pool thread, so pages of
//! concurrent jobs sharing the pool are not failed for contention. A cancelled job (the
//! request stopped waiting) renders and starts no further page, also when the cancellation
//! came while it waited for an in-flight permit. A panic in rendering or recognition fails that page only.

use std::fmt;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{sync_channel, Receiver, SyncSender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use docproc_core::ocr::options::raster_size;
use docproc_core::ocr::{OcrPage, PageWarning};
use docproc_core::sniff::has_pdf_header;

use crate::{PageImage, Rasterizer, Recognizer};

/// Bytes of memory budgeted per raster pixel: PDFium's grey bitmap, the encoded copy,
/// Leptonica's image, and Tesseract's working images.
pub const BYTES_PER_PIXEL_BUDGET: u64 = 8;

/// One OCR job.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OcrJob {
    /// 1-based pages, in request order (already cut to the page limit).
    pub pages: Vec<u32>,
    /// `+`-joined Tesseract languages.
    pub languages: String,
    /// Rasterization resolution.
    pub dpi: u32,
    /// Budget of one page (rendering plus recognition, without the wait for a pool thread).
    pub page_timeout: Duration,
    /// Largest raster, pixels.
    pub max_page_pixels: u64,
    /// Rendered pages waiting for or under recognition at once (at least 1).
    pub max_in_flight: usize,
}

/// How many rendered pages a job may hold at once: what the memory budget allows for pages
/// of the largest permitted size, at least one, at most the pool size.
pub fn pages_in_flight(max_job_memory_bytes: u64, max_page_pixels: u64, threads: usize) -> usize {
    let per_page = max_page_pixels
        .saturating_mul(BYTES_PER_PIXEL_BUDGET)
        .max(1);
    let fit = usize::try_from(max_job_memory_bytes / per_page).unwrap_or(usize::MAX);
    fit.clamp(1, threads.max(1))
}

/// Rasterizer, recognizer, and the recognition pool.
pub struct OcrEngine {
    rasterizer: Arc<dyn Rasterizer>,
    recognizer: Arc<dyn Recognizer>,
    pool: Arc<rayon::ThreadPool>,
    threads: usize,
}

impl fmt::Debug for OcrEngine {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("OcrEngine")
            .field("rasterizer", &self.rasterizer)
            .field("recognizer", &self.recognizer)
            .field("threads", &self.threads)
            .finish()
    }
}

/// The pool could not be created.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PoolError;

/// Returns a permit to the in-flight channel when dropped, even after a panic.
struct Permit(SyncSender<()>);

impl Drop for Permit {
    fn drop(&mut self) {
        let _ = self.0.try_send(());
    }
}

fn millis(elapsed: Duration) -> u64 {
    u64::try_from(elapsed.as_millis()).unwrap_or(u64::MAX)
}

fn store(results: &Mutex<Vec<Option<OcrPage>>>, index: usize, page: OcrPage) {
    let mut guard = results
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    if let Some(slot) = guard.get_mut(index) {
        *slot = Some(page);
    }
}

impl OcrEngine {
    /// An engine with a recognition pool of `threads` threads (at least one).
    pub fn new(
        rasterizer: Arc<dyn Rasterizer>,
        recognizer: Arc<dyn Recognizer>,
        threads: usize,
    ) -> Result<OcrEngine, PoolError> {
        let threads = threads.max(1);
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .thread_name(|index| format!("docproc-ocr-{index}"))
            .build()
            .map_err(|_| PoolError)?;
        Ok(OcrEngine {
            rasterizer,
            recognizer,
            pool: Arc::new(pool),
            threads,
        })
    }

    /// Size of the recognition pool.
    pub fn threads(&self) -> usize {
        self.threads
    }

    /// Runs `job` on `pdf`; blocks the calling thread. Pages come back in request order.
    /// An unreadable document fails every page with `pdf_open_failed`, as the Python path
    /// does.
    pub fn run(&self, pdf: &[u8], job: &OcrJob, cancel: &AtomicBool) -> Vec<OcrPage> {
        // A non-PDF (a ZIP or a zip bomb, an image) never reaches PDFium (R15-07).
        let opened = has_pdf_header(pdf)
            .then(|| catch_unwind(AssertUnwindSafe(|| self.rasterizer.open(pdf))));
        let document = match opened {
            Some(Ok(Ok(document))) => document,
            _ => {
                return job
                    .pages
                    .iter()
                    .map(|&page| OcrPage::failed(page, PageWarning::PdfOpenFailed, 0))
                    .collect()
            }
        };
        let results: Mutex<Vec<Option<OcrPage>>> = Mutex::new(vec![None; job.pages.len()]);
        let in_flight = job.max_in_flight.max(1);
        let (permits, waiting): (SyncSender<()>, Receiver<()>) = sync_channel(in_flight);
        for _ in 0..in_flight {
            let _ = permits.try_send(());
        }
        let page_count = document.page_count();
        let recognizer = &self.recognizer;
        let results_ref = &results;
        self.pool.in_place_scope(|scope| {
            for (index, &page_number) in job.pages.iter().enumerate() {
                // Checked again after the wait: a job cancelled while waiting for a permit
                // renders no further page.
                if cancel.load(Ordering::SeqCst)
                    || waiting.recv().is_err()
                    || cancel.load(Ordering::SeqCst)
                {
                    store(
                        results_ref,
                        index,
                        OcrPage::failed(page_number, PageWarning::Cancelled, 0),
                    );
                    continue;
                }
                let permit = Permit(permits.clone());
                let started = Instant::now();
                let rendered = render_page(&*document, page_number, page_count, job);
                let render_time = started.elapsed();
                let image = match rendered {
                    Ok(image) => image,
                    Err(warning) => {
                        let page = OcrPage::failed(page_number, warning, millis(render_time));
                        store(results_ref, index, page);
                        drop(permit);
                        continue;
                    }
                };
                let languages = job.languages.as_str();
                let (dpi, budget) = (job.dpi, job.page_timeout);
                scope.spawn(move |_| {
                    let _permit = permit;
                    let page = if cancel.load(Ordering::SeqCst) {
                        OcrPage::failed(page_number, PageWarning::Cancelled, 0)
                    } else {
                        recognize_page(
                            &**recognizer,
                            &image,
                            languages,
                            dpi,
                            page_number,
                            render_time,
                            budget,
                        )
                    };
                    store(results_ref, index, page);
                });
            }
        });
        let collected = results
            .into_inner()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        collected
            .into_iter()
            .zip(&job.pages)
            .map(|(page, &number)| {
                page.unwrap_or_else(|| OcrPage::failed(number, PageWarning::RecognizeFailed, 0))
            })
            .collect()
    }
}

fn render_page(
    document: &dyn crate::RasterDocument,
    page_number: u32,
    page_count: u32,
    job: &OcrJob,
) -> Result<PageImage, PageWarning> {
    if page_number == 0 || page_number > page_count {
        return Err(PageWarning::PageOutOfRange);
    }
    let measured = catch_unwind(AssertUnwindSafe(|| document.page_size(page_number)));
    let Ok(Ok((width_pt, height_pt))) = measured else {
        return Err(PageWarning::RenderFailed);
    };
    let (width, height) = raster_size(width_pt, height_pt, job.dpi);
    if u64::from(width) * u64::from(height) > job.max_page_pixels {
        return Err(PageWarning::PageTooLarge);
    }
    match catch_unwind(AssertUnwindSafe(|| {
        document.render(page_number, width, height)
    })) {
        Ok(Ok(image)) => Ok(image),
        _ => Err(PageWarning::RenderFailed),
    }
}

fn recognize_page(
    recognizer: &dyn Recognizer,
    image: &PageImage,
    languages: &str,
    dpi: u32,
    page_number: u32,
    render_time: Duration,
    budget: Duration,
) -> OcrPage {
    // The clock restarts here: the wait for a pool thread is not the page's own time.
    let started = Instant::now();
    let recognized = catch_unwind(AssertUnwindSafe(|| {
        recognizer.recognize(image, languages, dpi)
    }));
    let elapsed = render_time + started.elapsed();
    let duration_ms = millis(elapsed);
    match recognized {
        Ok(Ok(_)) if elapsed > budget => {
            OcrPage::failed(page_number, PageWarning::PageTimeout, duration_ms)
        }
        Ok(Ok(recognition)) => OcrPage::completed(
            page_number,
            &recognition.text,
            recognition.mean_confidence,
            duration_ms,
        ),
        _ => OcrPage::failed(page_number, PageWarning::RecognizeFailed, duration_ms),
    }
}

#[cfg(test)]
#[path = "engine_tests.rs"]
mod tests;
