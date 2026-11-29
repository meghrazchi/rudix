"""SAML attribute extraction skips nameless attributes and empty values."""

from __future__ import annotations

from lxml import etree

from app.domains.sso.services.saml_validation import _attributes

NS = "urn:oasis:names:tc:SAML:2.0:assertion"


def test_attributes_skip_unnamed_attributes_and_blank_values() -> None:
    assertion = etree.fromstring(
        f"""
<Assertion xmlns="{NS}">
  <AttributeStatement>
    <Attribute><AttributeValue>orphan</AttributeValue></Attribute>
    <Attribute Name="groups">
      <AttributeValue>admins</AttributeValue>
      <AttributeValue>  </AttributeValue>
    </Attribute>
  </AttributeStatement>
  <AttributeStatement>
    <Attribute Name="groups"><AttributeValue>staff</AttributeValue></Attribute>
  </AttributeStatement>
</Assertion>""".encode()
    )
    assert _attributes(assertion) == {"groups": ["admins", "staff"]}
