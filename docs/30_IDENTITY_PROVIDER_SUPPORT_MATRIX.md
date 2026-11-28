# Identity Provider Support Matrix

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Template (`0.9.0`, R09-10). Every identity-provider cell is **not yet verified**:
  no run against a real identity provider has been recorded. Automated fixture coverage is
  listed per row.
- `Last Updated`: 2026-11-28
- `Related Docs`: [07_API_DESIGN.md](./07_API_DESIGN.md),
  [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [22_AUTHORIZATION_SYSTEM.md](./22_AUTHORIZATION_SYSTEM.md),
  [roadmap/V0_9_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_9_0_IMPLEMENTATION_PLAN.md)

## Purpose

Rudix supports single sign-on with SAML 2.0 and user provisioning with SCIM 2.0. This page
records which identity providers (IdPs) have been checked against a Rudix staging
environment, and how. It starts as a template: a cell changes from "not yet verified" only
when an operator has run the procedure below and recorded the result.

Evidence rule: no result is written here unless the run happened. Automated tests use
responses shaped like each IdP's documented output and signed with keys generated at test
time; they show that Rudix handles that shape, not that the IdP interoperates.

## SAML

| IdP | SP-initiated SAML | IdP-initiated SAML | Attribute mapping | Automated fixture coverage |
|---|---|---|---|---|
| Okta | not yet verified | not yet verified | not yet verified | Signed Response, signed Assertion, both; `saml2` prefixes, `InclusiveNamespaces PrefixList="xs"`, `email`/`firstName`/`lastName` attributes |
| Microsoft Entra ID | not yet verified | not yet verified | not yet verified | Signed Assertion (default) and Response; default-namespace Assertion, seven-digit timestamps, WS-Federation claim URIs (`emailaddress`, `givenname`, `surname`, `displayname`) |
| Google Workspace | not yet verified | not yet verified | not yet verified | Signed Response and Assertion; email NameID, custom `email`/`firstName`/`lastName` mapping |
| OneLogin | not yet verified | not yet verified | not yet verified | None specific (generic signed fixtures only) |
| JumpCloud | not yet verified | not yet verified | not yet verified | None specific (generic signed fixtures only) |
| Keycloak | not yet verified | not yet verified | not yet verified | None specific (generic signed fixtures only) |

## SCIM

| IdP | Create | Update | Deactivate | Delete | Filters | PATCH style | Automated fixture coverage |
|---|---|---|---|---|---|---|---|
| Okta | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | `userName eq` lookup, PATCH without `path` (`{"active": false}`), PUT replace |
| Microsoft Entra ID | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | `Replace`/`Add` with capital letters, string booleans `"True"`/`"False"`, `name.givenName`, `emails[type eq "work"].value`, enterprise extension paths ignored |
| Google Workspace | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | None specific (generic SCIM tests only) |
| OneLogin | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | None specific (generic SCIM tests only) |
| JumpCloud | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | None specific (generic SCIM tests only) |
| Keycloak | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | not yet verified | None specific (Keycloak needs a SCIM extension) |

The tests are in `backend/tests/test_saml_validation.py`, `test_saml_signature_wrapping.py`
(1.0.0), `test_sso_callback_security.py`,
`test_scim_conformance.py`, and `test_scim_sso_rls_pg.py`; the fixtures in
`backend/tests/saml_support.py`.

## What Rudix requires

SAML (the callback refuses anything else with one generic `400 invalid_saml_response`; the
reason is in the audit log):

- the IdP signing certificate configured on the organisation (metadata import or pasted PEM;
  several certificates are allowed during a rotation, at most 16 in at most 64 KiB of text);
- a signed Response or signed Assertion, RSA-SHA256 or RSA-SHA512 (RSA-SHA1 only with
  `SSO_SAML_ALLOW_SHA1=true`), exclusive canonicalization;
- `Audience` equal to the SP entity ID, bearer `Recipient` equal to the ACS URL (both shown
  on the SSO admin page), `Destination` (when present) equal to the ACS URL, `Issuer` equal
  to the configured IdP entity ID (when set);
- an email address in the attribute mapped as `email`, a known email claim, or an email
  NameID.

Since `1.0.0`, when the IdP signs in a member whose account belongs to another organisation,
the session works only in the organisation whose SSO opened it and cannot change that
account's MFA or delete it (`SSO_RESTRICT_FOREIGN_IDENTITY_SESSIONS`, default true).

SCIM:

- base URL `/api/v1/scim/v2`, bearer token from the SCIM admin page;
- the SCIM `id` returned by Rudix is the Rudix user id; `externalId` still resolves for
  integrations linked before `0.9.0`;
- filters `userName eq`, `externalId eq`, `emails.value eq`, `emails[type eq "work"].value eq`;
- PATCH `add`, `replace`, `remove` on `active`, `displayName`, `name.givenName`,
  `name.familyName`, `userName`, `externalId`, `emails[type eq "work"].value`, or without a
  path. Standard attributes Rudix does not store (title, phone numbers, addresses, the
  enterprise extension) are accepted and ignored; other paths answer `400 invalidPath`.

## Staging procedure

Run against a staging deployment with the `0.9.0` defaults
(`SSO_SAML_REQUIRE_SIGNATURE=true`, `SSO_CALLBACK_TOKEN_IN_URL=false`) and, preferably,
`SSO_SAML_ALLOW_IDP_INITIATED=false` for the SP-initiated column.

1. Create a test organisation and a SAML app in the IdP. Use the SP entity ID and ACS URL
   from **Admin → SSO**. Import the IdP metadata XML (or paste the certificate) and check the
   page shows the certificate as configured.
2. SP-initiated: sign in from the Rudix login page with an email of the SSO domain. Record
   whether you land on the requested page signed in, and that the address bar never shows a
   token.
3. IdP-initiated: with `SSO_SAML_ALLOW_IDP_INITIATED=true`, start from the IdP dashboard.
4. Attribute mapping: check the display name and email of a user provisioned at first
   sign-in.
5. SCIM: enable SCIM, configure the IdP's SCIM app with the base URL and token, then assign a
   user (create), change the name and email (update), unassign or suspend (deactivate: the
   user's sessions end and refresh fails), and delete if the IdP supports it. Check the IdP's
   own filter probes and the PATCH style it sends in the audit log (`scim.user.*`).
6. Failures: every refused SAML response has an `auth.sso.callback.failed` audit row with the
   reason; refused SCIM requests answer the SCIM error schema.
7. With `mfa_required` on for the organisation, SSO members are not challenged (plan section
   8, step 3).

## Recording a result

Replace "not yet verified" in a cell with `verified <date>` and add a line under
[Results](#results): IdP and version or tenant type, Rudix commit or release, the settings
that differ from the defaults, what was checked, and anything that failed. A partial pass is
recorded as `partial <date>` with the reason. Never mark a cell from a test run alone.

## Results

None recorded yet.

## Limitations

- No encrypted assertions (`EncryptedAssertion` is refused).
- No signed AuthnRequests (the SP metadata says `AuthnRequestsSigned="false"`).
- No single logout.
- No SCIM Groups (`/Groups` answers a SCIM `404`), no bulk operations, no sorting, no ETags.
- Since `1.0.0` (R10-04) the signature cryptography is done by the maintained `signxml`
  library (`5.3.0`, exact pin in `backend/pyproject.toml`): reference resolution, the
  enveloped-signature transform, exclusive canonicalization, digest and signature value,
  against the configured certificates only. Rudix keeps its structure checks in front of it
  (one signature directly under the Response or the Assertion, exactly one reference to that
  element, the algorithms above, no other `ds:Signature` in the document) and reads identity
  only from the subtree `signxml` verified. Configured certificates are pinned keys: their
  validity dates are not enforced, as in 0.9.0.
- No independent third-party signed SAML vector is part of the tests yet: the published test
  fixtures of permissively licensed projects (for example `python3-saml`, `ruby-saml`) could
  not be obtained in the offline build environment. Every signed fixture is produced by
  `tests/saml_support.py` with the in-house canonicalization helpers; since `1.0.0` they are
  verified by `signxml`, an independent implementation, so the valid cases also show that the
  two agree. Signature wrapping and related attack vectors are in
  `tests/test_saml_signature_wrapping.py`. A vector signed by an IdP is still the first
  follow-up.
