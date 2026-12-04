//! Pure logic of rudix-docproc: the HTTP contract types, token verification, tenant scoping,
//! and limits. No I/O, no global state; every function is deterministic for its inputs.
//! Parsing and processing code added by R15-04 to R15-06 lives here too (`ocr`, R15-04;
//! `extract`, R15-05).

pub mod error;
pub mod extract;
pub mod limits;
pub mod ocr;
pub mod operation;
pub mod request;
pub mod scope;
pub mod sniff;
pub mod token;

pub use error::ErrorCode;
pub use limits::Limits;
pub use operation::Operation;
pub use request::{JobRequest, ValidatedRequest};
