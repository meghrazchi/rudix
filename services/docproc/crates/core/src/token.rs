//! Short-lived HMAC tokens signed by the backend (`DOCPROC_SHARED_SECRET`).
//!
//! Wire format: `v1.<payload>.<signature>` where `payload` is the base64url (no padding) of
//! the JSON claims and `signature` is the base64url (no padding) of
//! `HMAC-SHA256(secret, "v1." + payload)`. A token is scoped to one operation, one
//! organization, one document, and one object prefix, and lives at most `max_ttl` seconds.
//! The `nonce` claim is single use: the API admits each nonce once while its token is valid
//! (R15-07, `docproc_api::replay`), so a captured token cannot be replayed to the same
//! process.

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine as _;
use hmac::{Hmac, Mac};
use serde::{Deserialize, Serialize};
use sha2::Sha256;
use thiserror::Error;
use uuid::Uuid;

use crate::operation::Operation;
use crate::request::ValidatedRequest;
use crate::scope::{key_within_prefix, validate_prefix_for_organization};

type HmacSha256 = Hmac<Sha256>;

/// The version tag that starts every token.
pub const TOKEN_VERSION: &str = "v1";
/// The shortest shared secret accepted, in bytes.
pub const MIN_SECRET_LENGTH: usize = 32;
/// The longest token accepted, in bytes (checked before any decoding).
pub const MAX_TOKEN_LENGTH: usize = 4096;
/// Accepted `nonce` length range.
pub const NONCE_LENGTH: std::ops::RangeInclusive<usize> = 16..=128;

/// The signed claims.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Claims {
    /// The one operation the token allows.
    pub op: Operation,
    /// Organization ID (hyphenated UUID).
    pub org: String,
    /// Document ID (hyphenated UUID).
    pub doc: String,
    /// The object prefix the service may read and write under.
    pub prefix: String,
    /// Issued at, Unix seconds.
    pub iat: u64,
    /// Expires at, Unix seconds (exclusive).
    pub exp: u64,
    /// Random value, unique per token.
    pub nonce: String,
}

/// Why a token was refused (maps to `401 unauthorized`). Never carries token content.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Error)]
pub enum TokenError {
    /// Not `v1.<payload>.<signature>`, bad base64, or claims that do not parse.
    #[error("malformed token")]
    Malformed,
    /// No configured secret produced this signature.
    #[error("bad token signature")]
    BadSignature,
    /// `exp` is in the past.
    #[error("token expired")]
    Expired,
    /// `iat` is in the future beyond the allowed clock skew.
    #[error("token not yet valid")]
    NotYetValid,
    /// `exp - iat` exceeds the maximum lifetime, or `exp <= iat`.
    #[error("token lifetime not allowed")]
    BadLifetime,
    /// `nonce` length out of range.
    #[error("bad token nonce")]
    BadNonce,
}

/// Why a valid token does not cover the request (maps to `403 forbidden`).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Error)]
pub enum ScopeMismatch {
    /// The token was signed for another operation.
    #[error("operation not covered")]
    Operation,
    /// The token was signed for another organization.
    #[error("organization not covered")]
    Organization,
    /// The token was signed for another document.
    #[error("document not covered")]
    Document,
    /// The signed prefix does not belong to the organization.
    #[error("prefix outside organization")]
    Prefix,
    /// The object key is outside the signed prefix.
    #[error("object key not covered")]
    ObjectKey,
}

impl ScopeMismatch {
    /// A stable label for logs and metrics.
    pub fn as_str(self) -> &'static str {
        match self {
            ScopeMismatch::Operation => "operation",
            ScopeMismatch::Organization => "organization",
            ScopeMismatch::Document => "document",
            ScopeMismatch::Prefix => "prefix",
            ScopeMismatch::ObjectKey => "object_key",
        }
    }
}

/// Time checks for [`verify`].
#[derive(Clone, Copy, Debug)]
pub struct TokenPolicy {
    /// Current Unix time in seconds.
    pub now: u64,
    /// Longest allowed `exp - iat`, seconds.
    pub max_ttl_seconds: u64,
    /// Allowed clock skew for `iat`, seconds.
    pub clock_skew_seconds: u64,
}

fn signature(secret: &[u8], signing_input: &str) -> Result<HmacSha256, TokenError> {
    let mut mac = HmacSha256::new_from_slice(secret).map_err(|_| TokenError::BadSignature)?;
    mac.update(signing_input.as_bytes());
    Ok(mac)
}

/// Signs `claims` with `secret`. Used by tests and as the reference for the Python signer.
pub fn sign(claims: &Claims, secret: &[u8]) -> Result<String, TokenError> {
    let json = serde_json::to_vec(claims).map_err(|_| TokenError::Malformed)?;
    let payload = URL_SAFE_NO_PAD.encode(json);
    let signing_input = format!("{TOKEN_VERSION}.{payload}");
    let mac = signature(secret, &signing_input)?;
    let sig = URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes());
    Ok(format!("{signing_input}.{sig}"))
}

/// Verifies the format, the signature against any of `secrets` (current, then previous, for
/// rotation; constant-time comparison), and the lifetime. Returns the claims.
pub fn verify(token: &str, secrets: &[&[u8]], policy: TokenPolicy) -> Result<Claims, TokenError> {
    if token.len() > MAX_TOKEN_LENGTH {
        return Err(TokenError::Malformed);
    }
    let mut parts = token.split('.');
    let (Some(version), Some(payload), Some(sig), None) =
        (parts.next(), parts.next(), parts.next(), parts.next())
    else {
        return Err(TokenError::Malformed);
    };
    if version != TOKEN_VERSION || payload.is_empty() {
        return Err(TokenError::Malformed);
    }
    let sig = URL_SAFE_NO_PAD
        .decode(sig)
        .map_err(|_| TokenError::Malformed)?;
    let signing_input = &token[..version.len() + 1 + payload.len()];
    let signed = secrets.iter().any(|secret| {
        signature(secret, signing_input).is_ok_and(|mac| mac.verify_slice(&sig).is_ok())
    });
    if !signed {
        return Err(TokenError::BadSignature);
    }
    let json = URL_SAFE_NO_PAD
        .decode(payload)
        .map_err(|_| TokenError::Malformed)?;
    let claims: Claims = serde_json::from_slice(&json).map_err(|_| TokenError::Malformed)?;
    if !NONCE_LENGTH.contains(&claims.nonce.len()) {
        return Err(TokenError::BadNonce);
    }
    if claims.exp <= claims.iat || claims.exp - claims.iat > policy.max_ttl_seconds {
        return Err(TokenError::BadLifetime);
    }
    if claims.iat > policy.now.saturating_add(policy.clock_skew_seconds) {
        return Err(TokenError::NotYetValid);
    }
    if policy.now >= claims.exp {
        return Err(TokenError::Expired);
    }
    Ok(claims)
}

/// Checks that verified `claims` cover `operation` and `request`: same organization and
/// document, a prefix inside the organization, and an object key under the prefix.
pub fn authorize(
    claims: &Claims,
    operation: Operation,
    request: &ValidatedRequest,
) -> Result<(), ScopeMismatch> {
    if claims.op != operation {
        return Err(ScopeMismatch::Operation);
    }
    let org = Uuid::parse_str(&claims.org).map_err(|_| ScopeMismatch::Organization)?;
    if org != request.organization_id {
        return Err(ScopeMismatch::Organization);
    }
    let doc = Uuid::parse_str(&claims.doc).map_err(|_| ScopeMismatch::Document)?;
    if doc != request.document_id {
        return Err(ScopeMismatch::Document);
    }
    validate_prefix_for_organization(&claims.prefix, &request.organization_id)
        .map_err(|_| ScopeMismatch::Prefix)?;
    key_within_prefix(&request.object_key, &claims.prefix).map_err(|_| ScopeMismatch::ObjectKey)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Map;

    const SECRET: &[u8] = b"0123456789abcdef0123456789abcdef";
    const OTHER: &[u8] = b"fedcba9876543210fedcba9876543210";
    const ORG: &str = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f";
    const DOC: &str = "5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c";

    fn claims() -> Claims {
        Claims {
            op: Operation::Ocr,
            org: ORG.into(),
            doc: DOC.into(),
            prefix: format!("uploads/{ORG}/u/{DOC}"),
            iat: 1_000,
            exp: 1_120,
            nonce: "n".repeat(16),
        }
    }

    fn policy(now: u64) -> TokenPolicy {
        TokenPolicy {
            now,
            max_ttl_seconds: 300,
            clock_skew_seconds: 30,
        }
    }

    fn request() -> ValidatedRequest {
        ValidatedRequest {
            request_id: "r".into(),
            organization_id: Uuid::parse_str(ORG).unwrap_or_default(),
            document_id: Uuid::parse_str(DOC).unwrap_or_default(),
            object_key: format!("uploads/{ORG}/u/{DOC}.pdf"),
            options: Map::new(),
        }
    }

    fn signed(claims: &Claims) -> String {
        sign(claims, SECRET).unwrap_or_default()
    }

    #[test]
    fn known_answer_matches_the_python_reference() {
        // Computed independently with Python's hmac, hashlib, base64, and json
        // (separators=(",", ":"), claims in declaration order); R15-03 signs the same way.
        let token = signed(&claims());
        assert_eq!(token, include_str!("../tests/fixtures/token_v1.txt").trim());
    }

    #[test]
    fn verifies_a_fresh_token_with_current_or_previous_secret() {
        let token = signed(&claims());
        assert_eq!(verify(&token, &[SECRET], policy(1_000)), Ok(claims()));
        assert_eq!(
            verify(&token, &[OTHER, SECRET], policy(1_119)),
            Ok(claims())
        );
        assert_eq!(
            verify(&token, &[OTHER], policy(1_000)),
            Err(TokenError::BadSignature)
        );
        assert_eq!(
            verify(&token, &[], policy(1_000)),
            Err(TokenError::BadSignature)
        );
    }

    #[test]
    fn refuses_tampered_and_malformed_tokens() {
        let token = signed(&claims());
        let mut forged = claims();
        forged.org = "11111111-1111-4111-8111-111111111111".into();
        let forged_payload = signed(&forged);
        let spliced = format!(
            "{}.{}",
            &forged_payload[..forged_payload.rfind('.').unwrap_or(0)],
            &token[token.rfind('.').unwrap_or(0) + 1..]
        );
        assert_eq!(
            verify(&spliced, &[SECRET], policy(1_000)),
            Err(TokenError::BadSignature)
        );
        for bad in [
            "", "v1", "v1.a", "v1..sig", "v2.a.b", "v1.a.b.c", "v1.a.!!!",
        ] {
            assert_eq!(
                verify(bad, &[SECRET], policy(1_000)),
                Err(TokenError::Malformed),
                "{bad}"
            );
        }
        let long = "v".repeat(MAX_TOKEN_LENGTH + 1);
        assert_eq!(
            verify(&long, &[SECRET], policy(1_000)),
            Err(TokenError::Malformed)
        );
    }

    #[test]
    fn signed_garbage_payloads_are_malformed() {
        let sign_raw = |payload: &str| {
            let input = format!("v1.{payload}");
            let mac = signature(SECRET, &input).map(|m| m.finalize().into_bytes().to_vec());
            format!(
                "{input}.{}",
                URL_SAFE_NO_PAD.encode(mac.unwrap_or_default())
            )
        };
        assert_eq!(
            verify(&sign_raw("***"), &[SECRET], policy(1_000)),
            Err(TokenError::Malformed)
        );
        let not_claims = URL_SAFE_NO_PAD.encode(br#"{"op":"ocr"}"#);
        assert_eq!(
            verify(&sign_raw(&not_claims), &[SECRET], policy(1_000)),
            Err(TokenError::Malformed)
        );
    }

    #[test]
    fn enforces_lifetime_and_nonce() {
        let token = signed(&claims());
        assert_eq!(
            verify(&token, &[SECRET], policy(1_120)),
            Err(TokenError::Expired)
        );
        assert_eq!(
            verify(&token, &[SECRET], policy(969)),
            Err(TokenError::NotYetValid)
        );
        assert_eq!(verify(&token, &[SECRET], policy(970)), Ok(claims()));
        let mut long = claims();
        long.exp = long.iat + 301;
        assert_eq!(
            verify(&signed(&long), &[SECRET], policy(1_000)),
            Err(TokenError::BadLifetime)
        );
        let mut inverted = claims();
        inverted.exp = inverted.iat;
        assert_eq!(
            verify(&signed(&inverted), &[SECRET], policy(1_000)),
            Err(TokenError::BadLifetime)
        );
        let mut short_nonce = claims();
        short_nonce.nonce = "n".repeat(15);
        assert_eq!(
            verify(&signed(&short_nonce), &[SECRET], policy(1_000)),
            Err(TokenError::BadNonce)
        );
    }

    #[test]
    fn authorizes_only_the_signed_scope() {
        let request = request();
        assert_eq!(authorize(&claims(), Operation::Ocr, &request), Ok(()));
        assert_eq!(
            authorize(&claims(), Operation::Extract, &request),
            Err(ScopeMismatch::Operation)
        );
        let mut other_org = claims();
        other_org.org = "11111111-1111-4111-8111-111111111111".into();
        assert_eq!(
            authorize(&other_org, Operation::Ocr, &request),
            Err(ScopeMismatch::Organization)
        );
        let mut bad_org = claims();
        bad_org.org = "x".into();
        assert_eq!(
            authorize(&bad_org, Operation::Ocr, &request),
            Err(ScopeMismatch::Organization)
        );
        let mut other_doc = claims();
        other_doc.doc = "11111111-1111-4111-8111-111111111111".into();
        assert_eq!(
            authorize(&other_doc, Operation::Ocr, &request),
            Err(ScopeMismatch::Document)
        );
        let mut bad_doc = claims();
        bad_doc.doc = "x".into();
        assert_eq!(
            authorize(&bad_doc, Operation::Ocr, &request),
            Err(ScopeMismatch::Document)
        );
        // Cross-organization: a prefix of another tenant, even with this org in the claims.
        let mut foreign_prefix = claims();
        foreign_prefix.prefix = format!("uploads/11111111-1111-4111-8111-111111111111/u/{DOC}");
        assert_eq!(
            authorize(&foreign_prefix, Operation::Ocr, &request),
            Err(ScopeMismatch::Prefix)
        );
        let mut other_key = request.clone();
        other_key.object_key = format!("uploads/{ORG}/u/other.pdf");
        assert_eq!(
            authorize(&claims(), Operation::Ocr, &other_key),
            Err(ScopeMismatch::ObjectKey)
        );
    }

    #[test]
    fn labels_are_stable() {
        assert_eq!(ScopeMismatch::Operation.as_str(), "operation");
        assert_eq!(ScopeMismatch::Organization.as_str(), "organization");
        assert_eq!(ScopeMismatch::Document.as_str(), "document");
        assert_eq!(ScopeMismatch::Prefix.as_str(), "prefix");
        assert_eq!(ScopeMismatch::ObjectKey.as_str(), "object_key");
        assert_eq!(TokenError::Expired.to_string(), "token expired");
        assert_eq!(
            ScopeMismatch::Prefix.to_string(),
            "prefix outside organization"
        );
    }
}
