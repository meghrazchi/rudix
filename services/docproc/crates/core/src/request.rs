//! The JSON body every `/v1/<operation>` endpoint accepts, and its validation.

use serde::Deserialize;
use serde_json::{Map, Value};
use thiserror::Error;
use uuid::Uuid;

use crate::scope::{validate_key, ScopeError};

/// The longest `request_id` accepted.
pub const MAX_REQUEST_ID_LENGTH: usize = 128;

/// The body as sent by the backend (R15-03). Unknown fields are refused.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct JobRequest {
    /// The backend request or task ID, for log correlation.
    pub request_id: String,
    /// The organization that owns the document.
    pub organization_id: String,
    /// The document being processed.
    pub document_id: String,
    /// The object to read, under the prefix signed into the token.
    pub object_key: String,
    /// Operation-specific options (validated by each operation).
    #[serde(default)]
    pub options: Map<String, Value>,
}

/// A request whose identifiers and key passed validation.
#[derive(Clone, Debug, PartialEq)]
pub struct ValidatedRequest {
    /// Safe for logs: `[A-Za-z0-9._:-]`, at most [`MAX_REQUEST_ID_LENGTH`] characters.
    pub request_id: String,
    /// The organization that owns the document.
    pub organization_id: Uuid,
    /// The document being processed.
    pub document_id: Uuid,
    /// A canonical object key.
    pub object_key: String,
    /// Operation-specific options.
    pub options: Map<String, Value>,
}

/// Which field failed. The variants never carry the value.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Error)]
pub enum RequestError {
    /// `request_id` is empty, too long, or has characters outside `[A-Za-z0-9._:-]`.
    #[error("invalid request_id")]
    RequestId,
    /// `organization_id` is not a UUID.
    #[error("invalid organization_id")]
    OrganizationId,
    /// `document_id` is not a UUID.
    #[error("invalid document_id")]
    DocumentId,
    /// `object_key` is not a canonical object key.
    #[error("invalid object_key")]
    ObjectKey(ScopeError),
}

impl RequestError {
    /// The name of the field that failed, safe to return to the caller.
    pub fn field(self) -> &'static str {
        match self {
            RequestError::RequestId => "request_id",
            RequestError::OrganizationId => "organization_id",
            RequestError::DocumentId => "document_id",
            RequestError::ObjectKey(_) => "object_key",
        }
    }
}

fn valid_request_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= MAX_REQUEST_ID_LENGTH
        && value
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | ':' | '-'))
}

fn parse_uuid(value: &str) -> Option<Uuid> {
    // Hyphenated form only, as the backend sends it; any case is accepted and normalized.
    if value.len() != 36 {
        return None;
    }
    Uuid::parse_str(value).ok()
}

impl JobRequest {
    /// Validates identifiers and the key; the first failing field wins.
    pub fn validate(self) -> Result<ValidatedRequest, RequestError> {
        if !valid_request_id(&self.request_id) {
            return Err(RequestError::RequestId);
        }
        let organization_id =
            parse_uuid(&self.organization_id).ok_or(RequestError::OrganizationId)?;
        let document_id = parse_uuid(&self.document_id).ok_or(RequestError::DocumentId)?;
        validate_key(&self.object_key).map_err(RequestError::ObjectKey)?;
        Ok(ValidatedRequest {
            request_id: self.request_id,
            organization_id,
            document_id,
            object_key: self.object_key,
            options: self.options,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ORG: &str = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f";
    const DOC: &str = "5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c";

    fn body() -> JobRequest {
        JobRequest {
            request_id: "req-1:task.2_x".into(),
            organization_id: ORG.into(),
            document_id: DOC.to_uppercase(),
            object_key: format!("uploads/{ORG}/u/{DOC}.pdf"),
            options: Map::new(),
        }
    }

    #[test]
    fn validates_a_backend_request() {
        let valid = body().validate();
        let Ok(valid) = valid else {
            unreachable!("valid request refused");
        };
        assert_eq!(valid.organization_id.to_string(), ORG);
        assert_eq!(valid.document_id.to_string(), DOC);
        assert_eq!(valid.request_id, "req-1:task.2_x");
    }

    #[test]
    fn refuses_each_bad_field() {
        let mut bad = body();
        bad.request_id = String::new();
        assert_eq!(bad.validate().err(), Some(RequestError::RequestId));
        let mut bad = body();
        bad.request_id = "a".repeat(MAX_REQUEST_ID_LENGTH + 1);
        assert_eq!(bad.validate().err(), Some(RequestError::RequestId));
        let mut bad = body();
        bad.request_id = "id with space".into();
        assert_eq!(bad.validate().err(), Some(RequestError::RequestId));
        let mut bad = body();
        bad.organization_id = "not-a-uuid".into();
        assert_eq!(bad.validate().err(), Some(RequestError::OrganizationId));
        let mut bad = body();
        bad.organization_id = ORG.replace('-', "");
        assert_eq!(bad.validate().err(), Some(RequestError::OrganizationId));
        let mut bad = body();
        bad.document_id = "x".repeat(36);
        assert_eq!(bad.validate().err(), Some(RequestError::DocumentId));
        let mut bad = body();
        bad.object_key = "../etc/passwd".into();
        assert_eq!(
            bad.validate().err(),
            Some(RequestError::ObjectKey(ScopeError::NotCanonical))
        );
    }

    #[test]
    fn field_names_and_messages_are_safe() {
        assert_eq!(RequestError::RequestId.field(), "request_id");
        assert_eq!(RequestError::OrganizationId.field(), "organization_id");
        assert_eq!(RequestError::DocumentId.field(), "document_id");
        assert_eq!(
            RequestError::ObjectKey(ScopeError::Malformed).field(),
            "object_key"
        );
        assert_eq!(
            RequestError::ObjectKey(ScopeError::Malformed).to_string(),
            "invalid object_key"
        );
    }

    #[test]
    fn json_body_refuses_unknown_fields_and_defaults_options() {
        let json = format!(
            r#"{{"request_id":"r","organization_id":"{ORG}","document_id":"{DOC}","object_key":"k"}}"#
        );
        let parsed: Result<JobRequest, _> = serde_json::from_str(&json);
        assert!(parsed.is_ok_and(|request| request.options.is_empty()));
        let extra = json.replacen('{', r#"{"text":"secret","#, 1);
        assert!(serde_json::from_str::<JobRequest>(&extra).is_err());
    }
}
