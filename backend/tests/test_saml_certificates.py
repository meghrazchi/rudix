"""Parsing of configured IdP certificates (PEM blocks, chains, bare base64 DER).

The parser is linear in the input length and bounded in size and certificate count, so a
crafted configuration value cannot make the SAML path spend super-linear time.
"""

from __future__ import annotations

import time

import pytest

from app.domains.sso.services.saml_signature import (
    MAX_CERTIFICATE_TEXT_LENGTH,
    MAX_CERTIFICATES,
    SamlValidationError,
    certificate_count,
    load_certificates,
)
from tests.saml_support import rsa_keys


def _wrapped(b64: str) -> str:
    return "\n".join(b64[i : i + 64] for i in range(0, len(b64), 64))


def _serials(raw: str) -> list[int]:
    return [certificate.serial_number for certificate in load_certificates(raw)]


def test_single_pem_with_crlf_and_surrounding_whitespace() -> None:
    one = rsa_keys("Cert one")
    expected = _serials(one.cert_pem)
    assert len(expected) == 1
    assert _serials("\r\n  " + one.cert_pem.replace("\n", "\r\n") + "  \r\n") == expected


def test_pem_markers_are_case_insensitive() -> None:
    one = rsa_keys("Cert one")
    lowered = one.cert_pem.replace("BEGIN CERTIFICATE", "begin certificate").replace(
        "END CERTIFICATE", "End Certificate"
    )
    assert _serials(lowered) == _serials(one.cert_pem)


def test_pem_chain_keeps_order_and_ignores_text_between_blocks() -> None:
    one, two = rsa_keys("Cert one"), rsa_keys("Cert two")
    chain = f"subject=one\n{one.cert_pem}\nsubject=two\n{two.cert_pem}\n"
    assert _serials(chain) == _serials(one.cert_pem) + _serials(two.cert_pem)


def test_bare_base64_separators() -> None:
    one, two = rsa_keys("Cert one"), rsa_keys("Cert two")
    expected = _serials(one.cert_pem) + _serials(two.cert_pem)
    assert _serials(_wrapped(one.cert_b64) + "\n \t\n" + _wrapped(two.cert_b64)) == expected
    assert _serials(one.cert_b64 + "\r\n\r\n" + two.cert_b64) == expected
    assert _serials(one.cert_b64 + ", " + two.cert_b64) == expected
    assert _serials(one.cert_b64 + ";" + two.cert_b64 + ";") == expected


def test_begin_without_end_is_refused() -> None:
    one = rsa_keys("Cert one")
    with pytest.raises(SamlValidationError) as excinfo:
        load_certificates("-----BEGIN CERTIFICATE-----\n" + one.cert_b64)
    assert excinfo.value.code == "saml_certificate_invalid"


def test_empty_pem_body_is_refused() -> None:
    with pytest.raises(SamlValidationError) as excinfo:
        load_certificates("-----BEGIN CERTIFICATE----------END CERTIFICATE-----")
    assert excinfo.value.code == "saml_certificate_invalid"


def test_too_long_input_is_refused() -> None:
    one = rsa_keys("Cert one")
    padded = one.cert_pem + " " * MAX_CERTIFICATE_TEXT_LENGTH
    with pytest.raises(SamlValidationError) as excinfo:
        load_certificates(padded)
    assert excinfo.value.code == "saml_certificate_invalid"
    assert certificate_count(padded) is None


def test_too_many_certificates_are_refused() -> None:
    one = rsa_keys("Cert one")
    assert len(load_certificates("\n".join([one.cert_pem] * MAX_CERTIFICATES))) == (
        MAX_CERTIFICATES
    )
    with pytest.raises(SamlValidationError) as excinfo:
        load_certificates("\n".join([one.cert_pem] * (MAX_CERTIFICATES + 1)))
    assert excinfo.value.code == "saml_certificate_invalid"


@pytest.mark.parametrize(
    "unit",
    ["-----BEGIN CERTIFICATE-----a", "-----begin certificate-----a", "a\n \n", ",a"],
)
def test_adversarial_input_finishes_quickly(unit: str) -> None:
    raw = unit * (MAX_CERTIFICATE_TEXT_LENGTH // len(unit))
    assert len(raw) <= MAX_CERTIFICATE_TEXT_LENGTH
    started = time.perf_counter()
    with pytest.raises(SamlValidationError) as excinfo:
        load_certificates(raw)
    assert time.perf_counter() - started < 1.0
    assert excinfo.value.code == "saml_certificate_invalid"


def test_oversized_adversarial_input_is_refused_before_parsing() -> None:
    raw = "-----BEGIN CERTIFICATE-----a" * 100_000
    started = time.perf_counter()
    with pytest.raises(SamlValidationError):
        load_certificates(raw)
    assert time.perf_counter() - started < 1.0
