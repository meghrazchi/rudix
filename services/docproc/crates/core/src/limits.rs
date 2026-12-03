//! Resource limits for one service instance. Values come from `DOCPROC_*` settings (api
//! crate); this module holds the defaults and the consistency rules.

use thiserror::Error;

/// Every limit the service enforces or hands to the operations.
///
/// Enforced by the API layer in R15-02: `max_request_bytes`, `max_concurrent_jobs`,
/// `max_queued_jobs`, `request_timeout_ms`, and (through the scoped store) `max_file_bytes`.
/// The page, pixel, decompression, and memory limits are handed to every operation in its
/// job context and enforced by the operation (R15-04 onward: OCR enforces pages, page
/// pixels, memory through the rendered pages in flight, and the per-page budget).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// Largest JSON request body, bytes.
    pub max_request_bytes: usize,
    /// Largest object read from storage, bytes (matches `MAX_UPLOAD_SIZE_MB`, 25 MiB).
    pub max_file_bytes: u64,
    /// Most pages processed per document (the Python OCR path also stops at 100).
    pub max_pages: u32,
    /// Largest rasterized page, pixels (width x height).
    pub max_page_pixels: u64,
    /// Largest decompressed size of an archive-based format (zip bombs), bytes.
    pub max_decompressed_bytes: u64,
    /// Memory budget per job, bytes.
    pub max_job_memory_bytes: u64,
    /// Time budget per page, milliseconds.
    pub page_timeout_ms: u64,
    /// Time budget per request, milliseconds.
    pub request_timeout_ms: u64,
    /// Jobs running at once.
    pub max_concurrent_jobs: usize,
    /// Jobs waiting for a slot; one more is refused with `429`.
    pub max_queued_jobs: usize,
    /// `Retry-After` value on `429`, seconds.
    pub retry_after_seconds: u64,
}

impl Default for Limits {
    fn default() -> Self {
        Limits {
            max_request_bytes: 64 * 1024,
            max_file_bytes: 25 * 1024 * 1024,
            max_pages: 100,
            max_page_pixels: 40_000_000,
            max_decompressed_bytes: 256 * 1024 * 1024,
            max_job_memory_bytes: 1024 * 1024 * 1024,
            page_timeout_ms: 30_000,
            request_timeout_ms: 300_000,
            max_concurrent_jobs: 2,
            max_queued_jobs: 8,
            retry_after_seconds: 5,
        }
    }
}

/// The highest `max_page_pixels` accepted: a page buffer Tesseract can address with a C `int`.
pub const MAX_PAGE_PIXELS_CEILING: u64 = i32::MAX as u64;

/// A limit that is zero or inconsistent. Carries the setting name, never a secret.
#[derive(Clone, Debug, PartialEq, Eq, Error)]
#[error("invalid limit {0}")]
pub struct LimitError(pub &'static str);

impl Limits {
    /// Checks every limit is positive and the per-page timeout fits in the request timeout.
    pub fn validate(&self) -> Result<(), LimitError> {
        let positive: [(&'static str, u64); 10] = [
            ("DOCPROC_MAX_REQUEST_BYTES", self.max_request_bytes as u64),
            ("DOCPROC_MAX_FILE_BYTES", self.max_file_bytes),
            ("DOCPROC_MAX_PAGES", u64::from(self.max_pages)),
            ("DOCPROC_MAX_PAGE_PIXELS", self.max_page_pixels),
            (
                "DOCPROC_MAX_DECOMPRESSED_BYTES",
                self.max_decompressed_bytes,
            ),
            ("DOCPROC_MAX_JOB_MEMORY_BYTES", self.max_job_memory_bytes),
            ("DOCPROC_PAGE_TIMEOUT_MS", self.page_timeout_ms),
            ("DOCPROC_REQUEST_TIMEOUT_MS", self.request_timeout_ms),
            (
                "DOCPROC_MAX_CONCURRENT_JOBS",
                self.max_concurrent_jobs as u64,
            ),
            ("DOCPROC_RETRY_AFTER_SECONDS", self.retry_after_seconds),
        ];
        if let Some((name, _)) = positive.iter().find(|(_, value)| *value == 0) {
            return Err(LimitError(name));
        }
        if self.page_timeout_ms > self.request_timeout_ms {
            return Err(LimitError("DOCPROC_PAGE_TIMEOUT_MS"));
        }
        if self.max_decompressed_bytes < self.max_file_bytes {
            return Err(LimitError("DOCPROC_MAX_DECOMPRESSED_BYTES"));
        }
        // Tesseract takes the page size as C `int`s (R15-04).
        if self.max_page_pixels > MAX_PAGE_PIXELS_CEILING {
            return Err(LimitError("DOCPROC_MAX_PAGE_PIXELS"));
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_are_valid() {
        assert_eq!(Limits::default().validate(), Ok(()));
        // A zero queue is allowed: every job beyond the running ones is refused at once.
        let no_queue = Limits {
            max_queued_jobs: 0,
            ..Limits::default()
        };
        assert_eq!(no_queue.validate(), Ok(()));
    }

    #[test]
    fn zero_limits_are_refused_by_name() {
        let cases: [(&str, Limits); 4] = [
            (
                "DOCPROC_MAX_REQUEST_BYTES",
                Limits {
                    max_request_bytes: 0,
                    ..Limits::default()
                },
            ),
            (
                "DOCPROC_MAX_PAGES",
                Limits {
                    max_pages: 0,
                    ..Limits::default()
                },
            ),
            (
                "DOCPROC_MAX_CONCURRENT_JOBS",
                Limits {
                    max_concurrent_jobs: 0,
                    ..Limits::default()
                },
            ),
            (
                "DOCPROC_RETRY_AFTER_SECONDS",
                Limits {
                    retry_after_seconds: 0,
                    ..Limits::default()
                },
            ),
        ];
        for (name, limits) in cases {
            assert_eq!(limits.validate(), Err(LimitError(name)));
        }
    }

    #[test]
    fn inconsistent_limits_are_refused() {
        let page_longer = Limits {
            page_timeout_ms: 10,
            request_timeout_ms: 5,
            ..Limits::default()
        };
        assert_eq!(
            page_longer.validate(),
            Err(LimitError("DOCPROC_PAGE_TIMEOUT_MS"))
        );
        let small_decompressed = Limits {
            max_decompressed_bytes: 1,
            ..Limits::default()
        };
        assert_eq!(
            small_decompressed.validate(),
            Err(LimitError("DOCPROC_MAX_DECOMPRESSED_BYTES"))
        );
        let huge_pages = Limits {
            max_page_pixels: MAX_PAGE_PIXELS_CEILING + 1,
            ..Limits::default()
        };
        assert_eq!(
            huge_pages.validate(),
            Err(LimitError("DOCPROC_MAX_PAGE_PIXELS"))
        );
        assert_eq!(
            LimitError("DOCPROC_MAX_PAGES").to_string(),
            "invalid limit DOCPROC_MAX_PAGES"
        );
    }
}
