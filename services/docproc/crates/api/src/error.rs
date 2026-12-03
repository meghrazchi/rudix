//! The one error payload every endpoint returns:
//! `{"error": {"code", "message", "retryable", "field"?, "request_id"?}}`.

use axum::http::{header, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use docproc_core::ErrorCode;
use serde_json::{json, Map, Value};

/// A safe API error: a stable code, an optional field name, never a request value.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ApiError {
    /// The stable code.
    pub code: ErrorCode,
    /// The request field that failed validation, if any.
    pub field: Option<&'static str>,
    /// The validated request ID, when the body was valid enough to have one.
    pub request_id: Option<String>,
    /// `Retry-After` seconds (only with [`ErrorCode::Busy`]).
    pub retry_after_seconds: Option<u64>,
}

impl ApiError {
    /// An error with only a code.
    pub fn new(code: ErrorCode) -> ApiError {
        ApiError {
            code,
            field: None,
            request_id: None,
            retry_after_seconds: None,
        }
    }

    /// Adds the failing field name.
    pub fn with_field(mut self, field: &'static str) -> ApiError {
        self.field = Some(field);
        self
    }

    /// Adds the validated request ID.
    pub fn with_request_id(mut self, request_id: &str) -> ApiError {
        self.request_id = Some(request_id.to_string());
        self
    }

    /// Adds a `Retry-After` delay.
    pub fn with_retry_after(mut self, seconds: u64) -> ApiError {
        self.retry_after_seconds = Some(seconds);
        self
    }
}

impl From<ErrorCode> for ApiError {
    fn from(code: ErrorCode) -> ApiError {
        ApiError::new(code)
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let status = StatusCode::from_u16(self.code.http_status())
            .unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
        let mut error = Map::new();
        error.insert("code".into(), json!(self.code.as_str()));
        error.insert("message".into(), json!(self.code.message()));
        error.insert("retryable".into(), json!(self.code.retryable()));
        if let Some(field) = self.field {
            error.insert("field".into(), json!(field));
        }
        if let Some(request_id) = &self.request_id {
            error.insert("request_id".into(), json!(request_id));
        }
        let mut response = (status, Json(json!({ "error": Value::Object(error) }))).into_response();
        if let Some(seconds) = self.retry_after_seconds {
            if let Ok(value) = HeaderValue::from_str(&seconds.to_string()) {
                response.headers_mut().insert(header::RETRY_AFTER, value);
            }
        }
        response
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn builders_set_fields() {
        let error = ApiError::from(ErrorCode::Busy)
            .with_field("x")
            .with_request_id("r")
            .with_retry_after(5);
        assert_eq!(error.code, ErrorCode::Busy);
        assert_eq!(error.field, Some("x"));
        assert_eq!(error.request_id.as_deref(), Some("r"));
        assert_eq!(error.retry_after_seconds, Some(5));
        let response = error.into_response();
        assert_eq!(response.status(), StatusCode::TOO_MANY_REQUESTS);
        assert_eq!(
            response.headers().get(header::RETRY_AFTER),
            Some(&HeaderValue::from_static("5"))
        );
        let plain = ApiError::new(ErrorCode::Internal).into_response();
        assert_eq!(plain.status(), StatusCode::INTERNAL_SERVER_ERROR);
        assert!(plain.headers().get(header::RETRY_AFTER).is_none());
    }
}
