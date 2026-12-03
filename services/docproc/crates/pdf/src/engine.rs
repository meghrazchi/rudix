//! The page pipeline: pages are read in order on the calling thread (PDFium is serialized),
//! a batch at a time, and each batch is analysed in parallel on the pool. A batch holds at
//! most twice the pool size of page geometries, which bounds memory together with the
//! per-page glyph and segment caps of the reader.
//!
//! A page the reader cannot read is an empty page with `page_read_failed`, a panic in its
//! analysis an empty page with `analysis_failed` (the Python path records
//! `Page N extraction failed` the same way and goes on). A cancelled job (the request
//! stopped waiting) reads no further batch; its remaining pages are `cancelled`. A document
//! that routes on `page_limit` is opened for its page count only.

use std::fmt;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use docproc_core::extract::result::{ANALYSIS_FAILED, CANCELLED, PAGE_READ_FAILED};
use docproc_core::extract::{analyze_page, Page, PageGeometry, PageOptions};
use docproc_core::sniff::has_pdf_header;
use rayon::prelude::*;

use crate::{OpenError, PageError, PdfSource};

/// One extraction job.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ExtractJob {
    /// Pages beyond this are not extracted.
    pub max_pages: u32,
    /// The `max_pages` the caller asked for. A document longer than `max_pages` when that
    /// is below this routes to the Python path (`page_limit`) whatever its pages hold, so
    /// none of its pages is read.
    pub requested_max_pages: u32,
    /// What each page extracts.
    pub page: PageOptions,
}

/// What a job produced.
#[derive(Clone, Debug, PartialEq)]
pub struct ExtractRun {
    /// Pages in the document.
    pub page_count: u32,
    /// The extracted pages (at most `max_pages`), in order.
    pub pages: Vec<Page>,
}

/// The reader and the analysis pool.
pub struct ExtractEngine {
    source: Arc<dyn PdfSource>,
    pool: rayon::ThreadPool,
    threads: usize,
}

impl fmt::Debug for ExtractEngine {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ExtractEngine")
            .field("source", &self.source)
            .field("threads", &self.threads)
            .finish()
    }
}

/// The pool could not be created.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PoolError;

fn analyze(number: u32, geometry: Result<PageGeometry, PageError>, options: &PageOptions) -> Page {
    match geometry {
        Ok(geometry) => catch_unwind(AssertUnwindSafe(|| {
            analyze_page(number, &geometry, options)
        }))
        .unwrap_or_else(|_| Page::failed(number, ANALYSIS_FAILED)),
        Err(PageError) => Page::failed(number, PAGE_READ_FAILED),
    }
}

impl ExtractEngine {
    /// An engine with an analysis pool of `threads` threads (at least one).
    pub fn new(source: Arc<dyn PdfSource>, threads: usize) -> Result<ExtractEngine, PoolError> {
        let threads = threads.max(1);
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .thread_name(|index| format!("docproc-extract-{index}"))
            .build()
            .map_err(|_| PoolError)?;
        Ok(ExtractEngine {
            source,
            pool,
            threads,
        })
    }

    /// The pool size.
    pub fn threads(&self) -> usize {
        self.threads
    }

    /// Extracts `pdf`. Fails only when the document cannot be opened.
    pub fn run(
        &self,
        pdf: &[u8],
        job: &ExtractJob,
        cancel: &AtomicBool,
    ) -> Result<ExtractRun, OpenError> {
        // A non-PDF (a ZIP or a zip bomb, an image) never reaches PDFium (R15-07).
        if !has_pdf_header(pdf) {
            return Err(OpenError::Malformed);
        }
        let document = self.source.open(pdf)?;
        let page_count = document.page_count();
        if page_count > job.max_pages && job.max_pages < job.requested_max_pages {
            return Ok(ExtractRun {
                page_count,
                pages: Vec::new(),
            });
        }
        let last = page_count.min(job.max_pages);
        let batch = u32::try_from(self.threads.saturating_mul(2)).unwrap_or(u32::MAX);
        let mut pages: Vec<Page> = Vec::with_capacity(last as usize);
        let mut next = 1;
        while next <= last {
            if cancel.load(Ordering::SeqCst) {
                pages.extend((next..=last).map(|n| Page::failed(n, CANCELLED)));
                break;
            }
            let end = last.min(next.saturating_add(batch - 1));
            let read: Vec<(u32, Result<PageGeometry, PageError>)> = (next..=end)
                .map(|n| {
                    let geometry = catch_unwind(AssertUnwindSafe(|| document.geometry(n)))
                        .unwrap_or(Err(PageError));
                    (n, geometry)
                })
                .collect();
            let options = job.page;
            let analysed: Vec<Page> = self.pool.install(|| {
                read.into_par_iter()
                    .map(|(n, geometry)| analyze(n, geometry, &options))
                    .collect()
            });
            pages.extend(analysed);
            next = end.saturating_add(1);
            if end == u32::MAX {
                break;
            }
        }
        Ok(ExtractRun { page_count, pages })
    }
}

#[cfg(test)]
#[path = "engine_tests.rs"]
mod tests;
