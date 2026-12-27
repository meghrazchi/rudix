//! PDFium isolation (`DOCPROC_ISOLATE_PDFIUM`): the PDFium part of each `/v1/extract` and
//! `/v1/ocr` job runs in a child process of the same binary (`rudix-docproc worker`).
//!
//! A crafted PDF can make a PDFium call run for a very long time, and a PDFium call cannot
//! be cancelled; a crash in PDFium would take the whole service down. In a child process
//! both are contained: when the request stops waiting the child is killed, and a crash ends
//! only that job (`pdf_malformed`, so the backend falls back to the Python path). A child that
//! grows past its memory limit ([`memory`]) is killed with the same outcome.
//!
//! The child gets a cleared environment with only the settings it needs
//! ([`env::child_env`]): no shared secret, no storage credentials. It reads one request from
//! stdin, answers on stdout ([`protocol`]), and exits.

pub mod child;
pub mod env;
pub mod jobs;
pub mod memory;
pub mod protocol;
pub mod runner;

pub use jobs::{extract_in_worker, ocr_in_worker, response_cap};
pub use runner::{WorkerFailure, WorkerRunner};

/// The hidden subcommand that runs one job in a worker process.
pub const WORKER_SUBCOMMAND: &str = "worker";
