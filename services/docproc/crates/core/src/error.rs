//! Stable error codes shared by every layer of the service.
//!
//! The codes are part of the HTTP contract with the Python client (R15-03). Messages are fixed
//! strings: they never echo request values, object keys, tokens, or document text.

use serde::Serialize;

/// A typed, safe error code. `as_str` is the wire value.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ErrorCode {
    /// Missing, malformed, wrongly signed, or expired token.
    Unauthorized,
    /// A valid token that does not cover this operation, organization, document, or object.
    Forbidden,
    /// The request body failed validation.
    InvalidRequest,
    /// The request body or the referenced object is larger than the configured limit.
    PayloadTooLarge,
    /// The job queue is full; retry after the `Retry-After` delay.
    Busy,
    /// The job did not finish within the request timeout.
    Timeout,
    /// The operation exists in the contract but this build does not run it yet.
    NotImplemented,
    /// Object storage could not be reached or refused the request.
    StorageUnavailable,
    /// The referenced object does not exist.
    ObjectNotFound,
    /// Any other failure, including a panic in a job.
    Internal,
    /// The PDF needs a password (R15-05; the backend's `PDF_ENCRYPTED`).
    PdfEncrypted,
    /// The PDF cannot be opened (R15-05; the backend retries it on the Python path, which
    /// repairs more files, before failing with `TEXT_EXTRACTION_FAILED`).
    PdfMalformed,
}

impl ErrorCode {
    /// Every code, in declaration order.
    pub const ALL: [ErrorCode; 12] = [
        ErrorCode::Unauthorized,
        ErrorCode::Forbidden,
        ErrorCode::InvalidRequest,
        ErrorCode::PayloadTooLarge,
        ErrorCode::Busy,
        ErrorCode::Timeout,
        ErrorCode::NotImplemented,
        ErrorCode::StorageUnavailable,
        ErrorCode::ObjectNotFound,
        ErrorCode::Internal,
        ErrorCode::PdfEncrypted,
        ErrorCode::PdfMalformed,
    ];

    /// The wire value of the code.
    pub fn as_str(self) -> &'static str {
        match self {
            ErrorCode::Unauthorized => "unauthorized",
            ErrorCode::Forbidden => "forbidden",
            ErrorCode::InvalidRequest => "invalid_request",
            ErrorCode::PayloadTooLarge => "payload_too_large",
            ErrorCode::Busy => "busy",
            ErrorCode::Timeout => "timeout",
            ErrorCode::NotImplemented => "not_implemented",
            ErrorCode::StorageUnavailable => "storage_unavailable",
            ErrorCode::ObjectNotFound => "object_not_found",
            ErrorCode::Internal => "internal",
            ErrorCode::PdfEncrypted => "pdf_encrypted",
            ErrorCode::PdfMalformed => "pdf_malformed",
        }
    }

    /// The HTTP status code the API answers with.
    pub fn http_status(self) -> u16 {
        match self {
            ErrorCode::Unauthorized => 401,
            ErrorCode::Forbidden => 403,
            ErrorCode::InvalidRequest => 422,
            ErrorCode::PayloadTooLarge => 413,
            ErrorCode::Busy => 429,
            ErrorCode::Timeout => 504,
            ErrorCode::NotImplemented => 501,
            ErrorCode::StorageUnavailable => 503,
            ErrorCode::ObjectNotFound => 404,
            ErrorCode::Internal => 500,
            ErrorCode::PdfEncrypted | ErrorCode::PdfMalformed => 422,
        }
    }

    /// A fixed, safe message for the code.
    pub fn message(self) -> &'static str {
        match self {
            ErrorCode::Unauthorized => "Authentication failed",
            ErrorCode::Forbidden => "The token does not cover this request",
            ErrorCode::InvalidRequest => "The request is invalid",
            ErrorCode::PayloadTooLarge => "The request or object is too large",
            ErrorCode::Busy => "The service is busy; retry later",
            ErrorCode::Timeout => "The job did not finish in time",
            ErrorCode::NotImplemented => "The operation is not available in this build",
            ErrorCode::StorageUnavailable => "Object storage is unavailable",
            ErrorCode::ObjectNotFound => "The object was not found",
            ErrorCode::Internal => "Internal error",
            ErrorCode::PdfEncrypted => "The PDF is encrypted",
            ErrorCode::PdfMalformed => "The PDF cannot be opened",
        }
    }

    /// Whether the Python client may retry the same request (R15-03 backoff).
    pub fn retryable(self) -> bool {
        matches!(
            self,
            ErrorCode::Busy
                | ErrorCode::Timeout
                | ErrorCode::StorageUnavailable
                | ErrorCode::Internal
        )
    }
}

impl std::fmt::Display for ErrorCode {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.as_str())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wire_values_match_serde_and_are_unique() {
        let mut seen = std::collections::HashSet::new();
        for code in ErrorCode::ALL {
            let json = serde_json::to_string(&code).unwrap_or_default();
            assert_eq!(json, format!("\"{}\"", code.as_str()));
            assert!(seen.insert(code.as_str()));
            assert_eq!(code.to_string(), code.as_str());
            assert!(!code.message().is_empty());
        }
    }

    #[test]
    fn statuses_and_retry_policy() {
        assert_eq!(ErrorCode::Unauthorized.http_status(), 401);
        assert_eq!(ErrorCode::Forbidden.http_status(), 403);
        assert_eq!(ErrorCode::InvalidRequest.http_status(), 422);
        assert_eq!(ErrorCode::PayloadTooLarge.http_status(), 413);
        assert_eq!(ErrorCode::Busy.http_status(), 429);
        assert_eq!(ErrorCode::Timeout.http_status(), 504);
        assert_eq!(ErrorCode::NotImplemented.http_status(), 501);
        assert_eq!(ErrorCode::StorageUnavailable.http_status(), 503);
        assert_eq!(ErrorCode::ObjectNotFound.http_status(), 404);
        assert_eq!(ErrorCode::Internal.http_status(), 500);
        assert_eq!(ErrorCode::PdfEncrypted.http_status(), 422);
        assert_eq!(ErrorCode::PdfMalformed.http_status(), 422);
        let retryable: Vec<_> = ErrorCode::ALL
            .into_iter()
            .filter(|c| c.retryable())
            .collect();
        assert_eq!(
            retryable,
            vec![
                ErrorCode::Busy,
                ErrorCode::Timeout,
                ErrorCode::StorageUnavailable,
                ErrorCode::Internal
            ]
        );
    }
}
