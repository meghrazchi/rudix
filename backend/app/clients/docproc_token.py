"""Signer of the short-lived docproc tokens (R15-03).

The verifier is ``services/docproc/crates/core/src/token.rs``. Wire format
``v1.<payload>.<signature>``: ``payload`` is the unpadded base64url of the JSON claims
(``op``, ``org``, ``doc``, ``prefix``, ``iat``, ``exp``, ``nonce`` in that order, no
whitespace) and ``signature`` the unpadded base64url of
``HMAC-SHA256(secret, "v1." + payload)``. One token covers one operation, one organization,
one document, and one object prefix; a fresh nonce is drawn for every token, so a retried
attempt never reuses one. The service admits each nonce once (R15-07): a replayed token is
refused with ``401``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from enum import StrEnum

TOKEN_VERSION = "v1"
MIN_SECRET_BYTES = 32


class DocprocOperation(StrEnum):
    extract = "extract"
    ocr = "ocr"
    chunk = "chunk"
    normalize_scan = "normalize-scan"

    @property
    def path(self) -> str:
        return f"/v1/{self.value}"


@dataclass(frozen=True)
class TokenClaims:
    op: DocprocOperation
    org: str
    doc: str
    prefix: str
    iat: int
    exp: int
    nonce: str

    def to_json(self) -> str:
        payload = {
            "op": self.op.value,
            "org": self.org,
            "doc": self.doc,
            "prefix": self.prefix,
            "iat": self.iat,
            "exp": self.exp,
            "nonce": self.nonce,
        }
        return json.dumps(payload, separators=(",", ":"))


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def sign_claims(claims: TokenClaims, secret: bytes) -> str:
    """The token for ``claims``; raises ``ValueError`` for a secret under 32 bytes."""
    if len(secret) < MIN_SECRET_BYTES:
        raise ValueError("docproc secret must be at least 32 bytes")
    payload = _b64(claims.to_json().encode("utf-8"))
    signing_input = f"{TOKEN_VERSION}.{payload}"
    digest = hmac.new(secret, signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64(digest)}"


def issue_token(
    *,
    operation: DocprocOperation,
    organization_id: str,
    document_id: str,
    prefix: str,
    secret: bytes,
    now: int,
    ttl_seconds: int,
) -> str:
    """A token valid from ``now`` for ``ttl_seconds`` with a fresh random nonce."""
    claims = TokenClaims(
        op=operation,
        org=organization_id,
        doc=document_id,
        prefix=prefix,
        iat=now,
        exp=now + ttl_seconds,
        nonce=secrets.token_urlsafe(24),
    )
    return sign_claims(claims, secret)
