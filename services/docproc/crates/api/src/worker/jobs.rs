//! The extraction and OCR jobs run in a worker, with the outcomes mapped to what the
//! in-process path answers: the same result, the same open errors, `pdf_malformed` when the
//! worker died or answered nothing valid (the backend falls back to the Python path), and
//! `internal` (retryable, counted by the backend's circuit breaker) when no worker could be
//! started or it could not set itself up.

use std::time::Duration;

use docproc_core::ocr::OcrPage;
use docproc_core::ErrorCode;
use docproc_ocr::OcrJob;
use docproc_pdf::{ExtractJob, ExtractRun};

use super::protocol::{
    ExtractRequest, OcrRequest, OpenFailure, WorkerRequest, WorkerResponse, MAX_RESPONSE_BYTES,
};
use super::runner::{WorkerFailure, WorkerRunner};

/// The request of an extraction job.
pub fn extract_request(job: &ExtractJob) -> WorkerRequest {
    WorkerRequest::Extract(ExtractRequest {
        max_pages: job.max_pages,
        requested_max_pages: job.requested_max_pages,
        page: job.page,
    })
}

/// The extraction job of a request.
pub fn extract_job(request: &ExtractRequest) -> ExtractJob {
    ExtractJob {
        max_pages: request.max_pages,
        requested_max_pages: request.requested_max_pages,
        page: request.page,
    }
}

/// The request of an OCR job.
pub fn ocr_request(job: &OcrJob) -> WorkerRequest {
    WorkerRequest::Ocr(OcrRequest {
        pages: job.pages.clone(),
        languages: job.languages.clone(),
        dpi: job.dpi,
        page_timeout_ms: u64::try_from(job.page_timeout.as_millis()).unwrap_or(u64::MAX),
        max_page_pixels: job.max_page_pixels,
        max_in_flight: job.max_in_flight,
    })
}

/// The OCR job of a request.
pub fn ocr_job(request: &OcrRequest) -> OcrJob {
    OcrJob {
        pages: request.pages.clone(),
        languages: request.languages.clone(),
        dpi: request.dpi,
        page_timeout: Duration::from_millis(request.page_timeout_ms),
        max_page_pixels: request.max_page_pixels,
        max_in_flight: request.max_in_flight,
    }
}

/// The error code of a failed worker.
pub fn failure_code(failure: WorkerFailure) -> ErrorCode {
    match failure {
        WorkerFailure::Spawn | WorkerFailure::Setup => ErrorCode::Internal,
        WorkerFailure::Crashed | WorkerFailure::MemoryLimit => ErrorCode::PdfMalformed,
    }
}

/// The error code of a document the worker could not open.
pub fn open_failure_code(failure: OpenFailure) -> ErrorCode {
    match failure {
        OpenFailure::Encrypted => ErrorCode::PdfEncrypted,
        OpenFailure::Malformed => ErrorCode::PdfMalformed,
    }
}

/// The largest answer accepted from a worker: the protocol cap, or the job memory budget
/// when smaller.
pub fn response_cap(max_job_memory_bytes: u64) -> u64 {
    MAX_RESPONSE_BYTES.min(max_job_memory_bytes)
}

/// Runs an extraction job in a worker holding `slot` until it has exited.
pub async fn extract_in_worker<S: Send + 'static>(
    runner: &WorkerRunner,
    job: &ExtractJob,
    pdf: &[u8],
    max_response_bytes: u64,
    slot: S,
) -> Result<ExtractRun, ErrorCode> {
    match runner
        .run(&extract_request(job), pdf, max_response_bytes, slot)
        .await
    {
        Ok(WorkerResponse::Extract { page_count, pages }) => Ok(ExtractRun { page_count, pages }),
        Ok(WorkerResponse::OpenError(failure)) => Err(open_failure_code(failure)),
        Ok(WorkerResponse::Ocr { .. }) => Err(failure_code(WorkerFailure::Crashed)),
        Err(failure) => Err(failure_code(failure)),
    }
}

/// Runs an OCR job in a worker holding `slot` until it has exited. An open error cannot
/// come from the OCR pipeline (it fails every page instead); one is treated as a crash.
pub async fn ocr_in_worker<S: Send + 'static>(
    runner: &WorkerRunner,
    job: &OcrJob,
    pdf: &[u8],
    max_response_bytes: u64,
    slot: S,
) -> Result<Vec<OcrPage>, ErrorCode> {
    match runner
        .run(&ocr_request(job), pdf, max_response_bytes, slot)
        .await
    {
        Ok(WorkerResponse::Ocr { pages }) => Ok(pages),
        Ok(_) => Err(failure_code(WorkerFailure::Crashed)),
        Err(failure) => Err(failure_code(failure)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use docproc_core::extract::PageOptions;

    #[test]
    fn jobs_survive_the_request_round_trip() {
        let extract = ExtractJob {
            max_pages: 4,
            requested_max_pages: 9,
            page: PageOptions {
                min_chars_per_page: 30,
                tables: true,
                images: true,
                whitespace_tables: false,
            },
        };
        let WorkerRequest::Extract(request) = extract_request(&extract) else {
            unreachable!("an extract request");
        };
        assert_eq!(extract_job(&request), extract);
        let ocr = OcrJob {
            pages: vec![2, 1],
            languages: "eng".into(),
            dpi: 200,
            page_timeout: Duration::from_millis(1500),
            max_page_pixels: 1_000,
            max_in_flight: 3,
        };
        let WorkerRequest::Ocr(request) = ocr_request(&ocr) else {
            unreachable!("an ocr request");
        };
        assert_eq!(request.page_timeout_ms, 1500);
        assert_eq!(ocr_job(&request), ocr);
    }

    #[test]
    fn the_response_cap_is_the_smaller_budget() {
        assert_eq!(response_cap(u64::MAX), MAX_RESPONSE_BYTES);
        assert_eq!(response_cap(1024), 1024);
    }

    #[test]
    fn failures_map_to_codes() {
        assert_eq!(failure_code(WorkerFailure::Spawn), ErrorCode::Internal);
        assert_eq!(failure_code(WorkerFailure::Setup), ErrorCode::Internal);
        assert_eq!(
            failure_code(WorkerFailure::Crashed),
            ErrorCode::PdfMalformed
        );
        assert_eq!(
            failure_code(WorkerFailure::MemoryLimit),
            ErrorCode::PdfMalformed
        );
        assert_eq!(
            open_failure_code(OpenFailure::Encrypted),
            ErrorCode::PdfEncrypted
        );
        assert_eq!(
            open_failure_code(OpenFailure::Malformed),
            ErrorCode::PdfMalformed
        );
    }
}
