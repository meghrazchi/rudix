//! Object-key validation and prefix scoping (tenant isolation).
//!
//! Every object the service reads or writes must sit under the prefix the backend signed into
//! the token, and that prefix must belong to the token's organization: the backend stores
//! documents as `<root>/<organization_id>/...` (for example
//! `uploads/<org>/<user>/<document>.pdf`), so the second path segment is the organization.

use thiserror::Error;
use uuid::Uuid;

/// The longest object key or prefix accepted (S3 allows 1024 bytes).
pub const MAX_KEY_LENGTH: usize = 1024;

/// Why a key or prefix was refused. The variants never carry the key itself.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Error)]
pub enum ScopeError {
    /// Empty, too long, or containing characters outside `[A-Za-z0-9._/-]`.
    #[error("malformed object key")]
    Malformed,
    /// A leading or trailing `/`, an empty segment, or a `.` / `..` segment.
    #[error("object key path is not canonical")]
    NotCanonical,
    /// The prefix does not belong to the organization.
    #[error("prefix is outside the organization")]
    OutsideOrganization,
    /// The object key is not under the signed prefix.
    #[error("object key is outside the signed prefix")]
    OutsidePrefix,
}

fn allowed_char(c: char) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-' | '/')
}

/// Checks that `key` is a canonical relative object path: allowed characters only, no empty,
/// `.` or `..` segment, no leading or trailing `/`.
pub fn validate_key(key: &str) -> Result<(), ScopeError> {
    if key.is_empty() || key.len() > MAX_KEY_LENGTH || !key.chars().all(allowed_char) {
        return Err(ScopeError::Malformed);
    }
    if key
        .split('/')
        .any(|segment| segment.is_empty() || segment == "." || segment == "..")
    {
        return Err(ScopeError::NotCanonical);
    }
    Ok(())
}

/// Checks that `prefix` is canonical and that its second segment is `organization_id`
/// (lowercase, hyphenated, as the backend writes it).
pub fn validate_prefix_for_organization(
    prefix: &str,
    organization_id: &Uuid,
) -> Result<(), ScopeError> {
    validate_key(prefix)?;
    let expected = organization_id.hyphenated().to_string();
    match prefix.split('/').nth(1) {
        Some(segment) if segment == expected => Ok(()),
        _ => Err(ScopeError::OutsideOrganization),
    }
}

/// Checks that `key` is canonical and sits under `prefix` on a segment or extension boundary:
/// the key equals the prefix, the next character after it is `/`, or the next character is
/// `.` and the rest of the key is a file extension on the last segment (no further `/`). So
/// the prefix `uploads/o/u/doc` covers `uploads/o/u/doc.pdf` and `uploads/o/u/doc/page-1.json`,
/// but not `uploads/o/u/doc2.pdf` or the sibling directory `uploads/o/u/doc.x/page-1.json`.
/// The extension boundary needs a prefix of at least three segments (`root/org/...`): a prefix
/// that ends on the organization segment covers only that organization's folder, never
/// `uploads/o.pdf` next to it.
pub fn key_within_prefix(key: &str, prefix: &str) -> Result<(), ScopeError> {
    validate_key(key)?;
    let Some(rest) = key.strip_prefix(prefix) else {
        return Err(ScopeError::OutsidePrefix);
    };
    let below_organization = prefix.split('/').count() >= 3;
    let extension = below_organization && rest.starts_with('.') && !rest.contains('/');
    if rest.is_empty() || rest.starts_with('/') || extension {
        Ok(())
    } else {
        Err(ScopeError::OutsidePrefix)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ORG: &str = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f";

    fn org() -> Uuid {
        Uuid::parse_str(ORG).unwrap_or_default()
    }

    #[test]
    fn accepts_backend_upload_keys() {
        let key = format!("uploads/{ORG}/user/doc.pdf");
        assert_eq!(validate_key(&key), Ok(()));
    }

    #[test]
    fn refuses_malformed_keys() {
        for key in [
            "",
            "uploads/a b",
            "uploads/ä",
            "uploads\\x",
            "uploads/%2e%2e",
        ] {
            assert_eq!(validate_key(key), Err(ScopeError::Malformed), "{key}");
        }
        let long = "a".repeat(MAX_KEY_LENGTH + 1);
        assert_eq!(validate_key(&long), Err(ScopeError::Malformed));
        assert_eq!(validate_key(&"a".repeat(MAX_KEY_LENGTH)), Ok(()));
    }

    #[test]
    fn refuses_non_canonical_paths() {
        for key in [
            "/uploads/x",
            "uploads/x/",
            "uploads//x",
            "uploads/./x",
            "uploads/../x",
            "..",
        ] {
            assert_eq!(validate_key(key), Err(ScopeError::NotCanonical), "{key}");
        }
    }

    #[test]
    fn prefix_must_belong_to_the_organization() {
        let own = format!("uploads/{ORG}/user/doc");
        assert_eq!(validate_prefix_for_organization(&own, &org()), Ok(()));
        let other = "uploads/11111111-1111-4111-8111-111111111111/user/doc";
        assert_eq!(
            validate_prefix_for_organization(other, &org()),
            Err(ScopeError::OutsideOrganization)
        );
        // The organization must be the second segment, not anywhere in the path.
        let nested = format!("uploads/x/{ORG}/doc");
        assert_eq!(
            validate_prefix_for_organization(&nested, &org()),
            Err(ScopeError::OutsideOrganization)
        );
        assert_eq!(
            validate_prefix_for_organization("uploads", &org()),
            Err(ScopeError::OutsideOrganization)
        );
        let upper = format!("uploads/{}/doc", ORG.to_uppercase());
        assert_eq!(
            validate_prefix_for_organization(&upper, &org()),
            Err(ScopeError::OutsideOrganization)
        );
        assert_eq!(
            validate_prefix_for_organization("uploads/../x", &org()),
            Err(ScopeError::NotCanonical)
        );
    }

    #[test]
    fn key_must_sit_under_the_prefix_on_a_boundary() {
        let prefix = format!("uploads/{ORG}/user/doc");
        for key in [
            prefix.clone(),
            format!("{prefix}.pdf"),
            format!("{prefix}/page-1.json"),
        ] {
            assert_eq!(key_within_prefix(&key, &prefix), Ok(()), "{key}");
        }
        for key in [
            format!("{prefix}2.pdf"),
            format!("{prefix}.x/page-1.json"),
            format!("uploads/{ORG}/user/other.pdf"),
            "uploads/x".to_string(),
        ] {
            assert_eq!(
                key_within_prefix(&key, &prefix),
                Err(ScopeError::OutsidePrefix),
                "{key}"
            );
        }
        // A user-level prefix covers that user's folder but not a sibling folder `user.x`.
        let user = format!("uploads/{ORG}/user");
        assert_eq!(key_within_prefix(&format!("{user}/doc.pdf"), &user), Ok(()));
        assert_eq!(
            key_within_prefix(&format!("uploads/{ORG}/user.x/doc.pdf"), &user),
            Err(ScopeError::OutsidePrefix)
        );
        // An organization-level prefix covers the folder, not a file named after it.
        let organization = format!("uploads/{ORG}");
        assert_eq!(
            key_within_prefix(&format!("{organization}/user/doc.pdf"), &organization),
            Ok(())
        );
        assert_eq!(
            key_within_prefix(&format!("{organization}.pdf"), &organization),
            Err(ScopeError::OutsidePrefix)
        );
        assert_eq!(
            key_within_prefix(&format!("{prefix}/../other.pdf"), &prefix),
            Err(ScopeError::NotCanonical)
        );
    }

    #[test]
    fn errors_never_carry_the_key() {
        assert_eq!(ScopeError::Malformed.to_string(), "malformed object key");
        assert_eq!(
            ScopeError::NotCanonical.to_string(),
            "object key path is not canonical"
        );
        assert_eq!(
            ScopeError::OutsideOrganization.to_string(),
            "prefix is outside the organization"
        );
        assert_eq!(
            ScopeError::OutsidePrefix.to_string(),
            "object key is outside the signed prefix"
        );
    }
}
