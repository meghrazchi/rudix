//! The pipe protocol between the service and its PDFium worker process.
//!
//! A frame is a `u64` little-endian length followed by that many payload bytes. The parent
//! writes two frames to the worker's stdin: a JSON [`WorkerRequest`] header, then the raw
//! PDF. The worker answers with one JSON [`WorkerResponse`] frame on stdout and exits.
//!
//! Every frame has a cap: a longer length, a short read, or a zero-length frame is an error,
//! never a panic. Payloads are read incrementally up to the announced length, so a bogus
//! length never allocates more than the bytes actually received.

use std::io::{Read, Write};

use docproc_core::extract::{Page, PageOptions};
use docproc_core::ocr::OcrPage;
use serde::{Deserialize, Serialize};
use thiserror::Error;
use tokio::io::{AsyncRead, AsyncReadExt};

/// Largest request header frame (job parameters only; an OCR page list fits easily).
pub const MAX_HEADER_BYTES: u64 = 1024 * 1024;
/// Largest response frame: the result of one job, text included.
pub const MAX_RESPONSE_BYTES: u64 = 256 * 1024 * 1024;

/// Bytes of the length prefix.
const LENGTH_BYTES: usize = 8;

/// A frame could not be read or decoded. Never carries payload bytes.
#[derive(Debug, Error)]
pub enum FrameError {
    /// The announced length is zero.
    #[error("empty frame")]
    Empty,
    /// The announced length exceeds the cap.
    #[error("frame too large")]
    TooLarge,
    /// The stream ended before the frame did.
    #[error("truncated frame")]
    Truncated,
    /// The payload is not the expected JSON.
    #[error("invalid frame payload")]
    Invalid,
    /// Reading or writing the pipe failed.
    #[error("pipe error")]
    Io(#[from] std::io::Error),
}

/// An extraction job (`ExtractJob` of `docproc-pdf`).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExtractRequest {
    /// Pages beyond this are not extracted.
    pub max_pages: u32,
    /// The `max_pages` the caller asked for.
    pub requested_max_pages: u32,
    /// What each page extracts.
    pub page: PageOptions,
}

/// An OCR job (`OcrJob` of `docproc-ocr`).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OcrRequest {
    /// 1-based pages, in request order.
    pub pages: Vec<u32>,
    /// `+`-joined Tesseract languages.
    pub languages: String,
    /// Rasterization resolution.
    pub dpi: u32,
    /// Budget of one page, milliseconds.
    pub page_timeout_ms: u64,
    /// Largest raster, pixels.
    pub max_page_pixels: u64,
    /// Rendered pages in flight at once.
    pub max_in_flight: usize,
}

/// The request header: which operation, with its parameters.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
pub enum WorkerRequest {
    /// `/v1/extract`.
    Extract(ExtractRequest),
    /// `/v1/ocr`.
    Ocr(OcrRequest),
}

/// Why the worker could not open the document.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OpenFailure {
    /// The document needs a password.
    Encrypted,
    /// Not a PDF, or too damaged to open.
    Malformed,
}

/// The worker's answer.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
pub enum WorkerResponse {
    /// An extraction result (`ExtractRun` of `docproc-pdf`).
    Extract {
        /// Pages in the document.
        page_count: u32,
        /// The extracted pages, in order.
        pages: Vec<Page>,
    },
    /// The OCR pages, in request order.
    Ocr {
        /// One entry per requested page.
        pages: Vec<OcrPage>,
    },
    /// The document could not be opened.
    OpenError(OpenFailure),
}

/// The bytes of one frame: length prefix and payload.
pub fn encode_frame(payload: &[u8]) -> Vec<u8> {
    let mut frame = Vec::with_capacity(LENGTH_BYTES + payload.len());
    frame.extend_from_slice(&(payload.len() as u64).to_le_bytes());
    frame.extend_from_slice(payload);
    frame
}

/// The payload length of a frame prefix, checked against `max`.
pub fn frame_length(prefix: [u8; LENGTH_BYTES], max: u64) -> Result<u64, FrameError> {
    match u64::from_le_bytes(prefix) {
        0 => Err(FrameError::Empty),
        length if length > max => Err(FrameError::TooLarge),
        length => Ok(length),
    }
}

fn eof_is_truncation(error: std::io::Error) -> FrameError {
    if error.kind() == std::io::ErrorKind::UnexpectedEof {
        FrameError::Truncated
    } else {
        FrameError::Io(error)
    }
}

fn complete(payload: Vec<u8>, length: u64) -> Result<Vec<u8>, FrameError> {
    if payload.len() as u64 == length {
        Ok(payload)
    } else {
        Err(FrameError::Truncated)
    }
}

/// Writes one frame.
pub fn write_frame<W: Write>(writer: &mut W, payload: &[u8]) -> Result<(), FrameError> {
    writer.write_all(&(payload.len() as u64).to_le_bytes())?;
    writer.write_all(payload)?;
    Ok(())
}

/// Reads one frame of at most `max` payload bytes.
pub fn read_frame<R: Read>(reader: &mut R, max: u64) -> Result<Vec<u8>, FrameError> {
    let mut prefix = [0u8; LENGTH_BYTES];
    reader.read_exact(&mut prefix).map_err(eof_is_truncation)?;
    let length = frame_length(prefix, max)?;
    let mut payload = Vec::new();
    reader.take(length).read_to_end(&mut payload)?;
    complete(payload, length)
}

/// Reads one frame of at most `max` payload bytes from an async reader.
pub async fn read_frame_async<R: AsyncRead + Unpin>(
    reader: &mut R,
    max: u64,
) -> Result<Vec<u8>, FrameError> {
    let mut prefix = [0u8; LENGTH_BYTES];
    reader
        .read_exact(&mut prefix)
        .await
        .map_err(eof_is_truncation)?;
    let length = frame_length(prefix, max)?;
    let mut payload = Vec::new();
    reader.take(length).read_to_end(&mut payload).await?;
    complete(payload, length)
}

/// Serializes a message as a frame payload.
pub fn to_payload<T: Serialize>(message: &T) -> Result<Vec<u8>, FrameError> {
    serde_json::to_vec(message).map_err(|_| FrameError::Invalid)
}

/// Parses a frame payload.
pub fn from_payload<T: for<'de> Deserialize<'de>>(payload: &[u8]) -> Result<T, FrameError> {
    serde_json::from_slice(payload).map_err(|_| FrameError::Invalid)
}

#[cfg(test)]
#[path = "protocol_tests.rs"]
mod tests;
