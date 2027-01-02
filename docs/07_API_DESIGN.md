# 07 - API Design

## Reports API (F349)

### Answer quality report (F351)

`GET /api/v1/reports/answer-quality` returns the reviewer/admin answer-quality read model:
aggregate confidence and citation metrics, confidence distribution, daily trends, low-confidence
collections, bad-feedback categories, and a paginated answer table. It accepts bounded `from`/`to`
ranges plus `collection_id`, `source_id`, `user_id`, `warning`, `confidence`, `sort`, `direction`,
`page`, and `page_size` filters.

`GET /api/v1/reports/answer-quality/{message_id}` returns the question, final answer, confidence
reasons, warnings, feedback/evaluation links, and only those cited sources the viewer may access.
Both endpoints require `reviewer`, `admin`, or `owner`; inaccessible or cross-organization details
return `404`.

`POST /api/v1/reports/events` records a typed, content-free reporting fact. Supported
categories are question, answer, citation, confidence, feedback, indexing,
connector sync, permission, export, and audit. The strict request schema rejects
unknown fields, so questions, answers, source text, snippets, credentials, and
arbitrary metadata cannot enter or leave the reporting store.

`GET /api/v1/reports` returns a stable envelope with `metrics`, `chart`, `table`,
`action_items`, and `pagination`. Both endpoints require an organization owner or
admin. Organization scope always comes from the authenticated principal and cannot
be overridden by a query parameter.

Filters: `from`, `to`, `category`, `workspace_id`, `collection_id`, `connector_id`,
`user_id`, `team_id`, and `source_id`. Table controls: `page` (1-based), `page_size`
(maximum 200), `sort`, and `direction`. Date ranges are limited to 366 days. The
event table has composite tenant/date indexes for the high-cardinality dimensions.

Report rows contain identifiers and numeric operational facts only; they never
contain filenames, source titles/URLs, questions, answers, citations snippets, or
document content. Frontends must resolve any source label through its existing
permission-checked source endpoint.

FastAPI exposes the production backend API.

## API principles

1. Every endpoint must verify authentication unless it is explicitly documented
   as a public endpoint.
2. Every document operation must check organization membership.
3. Long-running work must be handled by Celery.
4. API responses must be typed with Pydantic schemas.
5. Errors must use consistent JSON format.
6. File access must use signed URLs or backend proxying.
7. Query endpoints must apply Qdrant metadata filters.

## Common headers

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

## Authentication

Rudix supports two auth modes:

- external identity providers handled through JWT verification
- app-managed auth with database-backed passwords, JWT access tokens, and HttpOnly refresh cookies

### App auth session flow

#### POST `/auth/login`

Authenticates a user with email and password.

- Returns an access token plus session metadata, including `session_id`
- Sets the refresh token in an HttpOnly cookie
- Locks accounts after repeated failed logins

#### POST `/auth/token/refresh`

Rotates the refresh session using the HttpOnly cookie.

- Reads the refresh token from the cookie first
- Falls back to the request body only for compatibility
- Replaces the old refresh session with a new one
- Returns a new access token plus session metadata

#### POST `/auth/logout`

Revokes the current refresh session and clears the cookie.

#### POST `/auth/logout-all`

Revokes every active refresh session for the authenticated user.

#### GET `/auth/session`

Returns the current authenticated session state derived from the bearer token.

#### GET `/auth/sessions`

Returns the active refresh sessions for the authenticated user.

#### SSO callback redirects

When the SAML callback is received as a browser form post, the backend issues the refresh
cookie and redirects to `{FRONTEND_BASE_URL}/sso/callback?next=<path>&status=ok`. Since
`0.9.0` (R09-10) the URL carries no access token or session data: the callback page restores
the session with `POST /auth/token/refresh` (refresh cookie) through the refresh coordinator.
`next` comes from the RelayState and is accepted only as a relative path (starts with `/`,
not `//`, no backslash, scheme, or control character); anything else becomes `/dashboard`.
The page validates `next` the same way. API clients still receive the session as JSON when
they do not send a browser-form payload.

Legacy: `SSO_CALLBACK_TOKEN_IN_URL=true` (deprecated `0.9.0`, kept in `1.0.0`, removal `1.1.0`)
adds the old
`access_token`, `user_id`, `email`, `role`, `organization_id`, `organization_name`, and
`session_id` parameters; the page still parses them, moves the token into memory, and
replaces the URL so the token leaves the address bar and the history entry (R07-09).

#### Session hint cookie

Additive and off by default (`APP_AUTH_SESSION_HINT_COOKIE_ENABLED=false`, R07-09). When
enabled, every response that sets the refresh cookie (login, refresh, SSO JSON and redirect
paths) also sets `rudix_session_hint=1` (`APP_AUTH_SESSION_HINT_COOKIE_NAME`) with
`HttpOnly`, the refresh cookie's `Secure` and `SameSite`, `Path=/`,
`Domain=APP_AUTH_SESSION_HINT_COOKIE_DOMAIN` and `Max-Age=APP_AUTH_REFRESH_TOKEN_TTL_SECONDS`.
Logout, logout-all and every `401` or `403` from `/auth/token/refresh` (missing, invalid or
revoked token `401`; reused token or cross-organisation `403`) clear it; a `429` or the
Origin-check `403` leaves it. The value carries no secret, claim or role and authorises nothing; the frontend
route gate (`RUDIX_ROUTE_GATE=enforce`) only checks that it exists. Response bodies and the
refresh cookie are unchanged.

With `APP_AUTH_COOKIE_SAME_SITE=none`, `POST /auth/token/refresh` and `POST /auth/logout`
return `403` with `error.code = "csrf_origin_rejected"` when the `Origin` header is missing or
not in `CORS_ORIGINS`. With `lax` or `strict` nothing changes.

### Account verification and password reset (0.9.0)

No self-serve signup: there is no `POST /auth/register`, and `/signup` keeps redirecting to
`/login`. Accounts come from invitations, SCIM, and SSO. All four routes are public (router
`auth_account.py`, tag `auth-account`):

| Route | Body | Success | Errors |
|---|---|---|---|
| `POST /auth/forgot-password` | `{email}` | `202 {"accepted": true}` | `422` malformed address, `429` rate limit |
| `POST /auth/resend-verification` | `{email}` | `202 {"accepted": true}` | `422`, `429` |
| `POST /auth/reset-password` | `{token, new_password}` | `200 {"reset": true}` | `400`, `422 password_policy_failed` |
| `POST /auth/verify-email` | `{token}` | `200 {"verified": true}` | `400` |

- The two mail routes answer the same `202` body for every address (known, unknown, inactive,
  SSO-only, capped in the worker); they only rate-limit (per IP and per SHA-256 of the address)
  and enqueue `auth.account.send_password_reset` / `auth.account.send_verification`. A broker
  failure is logged and still answers `202`. `429` comes only from the limiter and is keyed the
  same way for existing and unknown addresses (`error.code = "rate_limit_exceeded"`,
  `Retry-After`, `details.retry_after_seconds`).
- The worker sends a reset link only to active users with a password, and a verification link
  only to active Rudix-provisioned users (`provisioned_by = manual`) whose address is not yet
  verified; SSO and SCIM users count as verified. Links put the token in the fragment:
  `{FRONTEND_BASE_URL}/reset-password#token=...` and `/verify-email#token=...`.
- Every unusable token (unknown, expired, consumed, wrong purpose, deactivated user) answers
  `400` with `detail = {"code": "invalid_or_expired_token", "message": ...}`.
- `reset-password` checks the password policy before it consumes the token, so a rejected
  password keeps the link usable: `422` with `detail = {"code": "password_policy_failed",
  "violations": [...], "policy": {...}}`; codes `too_short`, `too_long`,
  `missing_character_classes`, `matches_email`, `breached`. On success it sets the password,
  clears the lockout counters, revokes every refresh session of the user (old access tokens
  answer `401` too), revokes the user's other reset tokens, writes the audit event
  `auth.password.reset.completed`, and queues the "password changed" email.
- `verify-email` sets `users.email_verified_at` and writes `auth.email.verified`.
- Login: with `AUTH_EMAIL_VERIFICATION_REQUIRED=true`, a correct password for a manual user
  created at or after `AUTH_EMAIL_VERIFICATION_ENFORCED_FROM` without a verified address answers
  `403` with `detail.code = "email_not_verified"` (audit `auth.login.blocked`). Off by default.
- `POST /team/invitations/accept` is rate-limited per IP
  (`RATE_LIMIT_AUTH_INVITATION_ACCEPT_IP_REQUESTS` per `RATE_LIMIT_WINDOW_SECONDS`), applies
  the password policy (`422 password_policy_failed`), sets `email_verified_at`, and never
  overwrites an existing password: the response adds `existing_account` and `password_set`.
- `POST /security/change-password` applies the same policy; its messages for the length checks
  are unchanged, other violations answer `422 password_policy_failed`.
- `GET /admin/usage-adoption/funnel` appends the account steps `invited`,
  `accepted_invitation`, `verified_email`, `first_login` with `group = "account"` (existing
  steps carry `group = "activation"`); `GET /admin/usage-adoption/charts` adds
  `account_funnel`. `verified_email` counts users with `email_verified_at` and every SSO- or
  SCIM-provisioned user. The OpenAPI `400`/`422` models of these routes describe the served
  envelope (`error` plus the structured body in `detail`).

### Multi-factor authentication (0.9.0)

TOTP (RFC 6238: SHA-1, 6 digits, 30 s, `AUTH_MFA_TOTP_WINDOW_STEPS` steps of drift) with
single-use recovery codes. Users without a factor, API keys, service accounts, and SSO sessions
keep today's behaviour; `mfa_required` stays false unless an admin turns it on.

**Login union.** `POST /auth/login` answers `AuthSessionResponse` (unchanged, plus
`mfa_required: false`, and `mfa_enrolment_due_at` only during an organisation's grace period) or
`AuthMfaChallengeResponse` `{mfa_required: true, challenge_token, methods, expires_in,
enrolment_required}` without a cookie. `enrolment_required: true` means the organisation requires
MFA past its grace period and the user has no factor: the token only opens enrolment.

| Method and path | Auth | Body | Answer |
|---|---|---|---|
| `GET /auth/mfa/status` | session | | `enrolled`, `pending_enrolment`, `recovery_codes_remaining`, `organization_mfa_required`, `enrolment_due_at`, `step_up_mode`, `step_up_required` |
| `POST /auth/mfa/totp/enroll` | session | `{password}` | `{secret, otpauth_uri, expires_in}` (pending factor; replaces an older pending one) |
| `POST /auth/mfa/totp/confirm` | session | `{code}` | `{recovery_codes}` once; marks the current session MFA-verified and revokes the user's other sessions |
| `POST /auth/mfa/verify` | challenge token | `{challenge_token, code}` or `{challenge_token, recovery_code}` | `AuthSessionResponse` and the refresh cookie |
| `POST /auth/mfa/enrolment/start` | enrolment token | `{challenge_token}` | `{secret, otpauth_uri, expires_in}` |
| `POST /auth/mfa/enrolment/confirm` | enrolment token | `{challenge_token, code}` | `AuthSessionResponse` plus `recovery_codes` and the cookie |
| `POST /auth/mfa/step-up` | session | `{code}` or `{recovery_code}` | `{step_up_token, expires_in}` |
| `POST /auth/mfa/recovery-codes/regenerate` | session, step-up | | `{recovery_codes}` |
| `DELETE /auth/mfa/totp` | session, step-up | | `{disabled}`; 409 `mfa_required_by_policy` while any of the user's organisations requires MFA |
| `POST /team/members/{member_id}/mfa/reset` | owner, step-up | `{reason}` | `{member_id, user_id, factors_removed, sessions_revoked}`; 404 outside the organisation, 409 for yourself |
| `POST /team/members/{member_id}/deactivate` | `team_manage`, step-up | | the member; ends every session of the account; 404 outside the organisation, 403 `foreign_identity`, 409 for the last owner who can act |
| `POST /team/members/{member_id}/set-password` | `team_manage`, step-up | `{password}` | `{member_id, password_set}`; ends every session of the account; 422 `password_policy_failed` with `violations`, 403 `foreign_identity` |
| `DELETE /team/members/{member_id}` | `team_manage`, step-up | | `{removed}`; ends the sessions in this organisation; 409 for owners |
| `POST /team/members/{member_id}/reactivate` | `team_manage`, step-up | | the member (`status`, `is_active`); 404 outside the organisation, 403 `foreign_identity`, 403 `plan_limit_exceeded` |
| `GET /security/login-policy`, `PATCH` (step-up) | owner/admin | `mfa_required`, `mfa_grace_period_days` (0 to 90) | additive `mfa_grace_period_days`, `mfa_required_since`; turning it on needs your own factor (409 `enrol_before_requiring`) |
| `GET /security/sessions`, `DELETE /security/sessions/{id}`, `POST /security/sessions/revoke-all` | session | | the caller's real sessions; revoke-all keeps the current one and returns `revoked_count` |

**Organization lifecycle** (1.7.0, R17-03): `organizations.lifecycle_state` is `active` (the default
for every organization), `importing`, `import_failed` or `read_only`. Login and organization
switching never offer `importing` or `import_failed` organizations. In a `read_only` organization
every write (any method but GET, HEAD and OPTIONS) answers `403 organization_read_only`; while an
organization is `importing` or `import_failed` writes answer `409 organization_importing`. Reads,
the `/admin/portability/*` routes and session management (`/auth/*`, `/me/sign-out-all`: login,
logout, MFA, password) are unaffected; exemptions are matched from the start of the path with the
optional `/api[/vN]` prefix. Decision: POSTs that look like reads (chat query, saved search) stay
blocked in `read_only`, because they persist messages and usage records; the error message says so.
The chat WebSocket refuses the handshake (close code `4403`) and SCIM write methods answer
`403` (read-only) or `409` (importing) in the SCIM error schema, so no write path bypasses the
gate. MFA challenges for an organization that is `importing` or `import_failed` are rejected like
an expired token. Schedulers (retention purge, connector sync poll) skip organizations that are
not `active`. A running full job that has not been updated for `PORTABILITY_JOB_STALE_SECONDS` no
longer counts against the per-organization or the instance-wide limit; ended jobs without an
expiry are purged after `PORTABILITY_ARCHIVE_EXPIRY_DAYS`.

**Error codes** (under `detail`, also `error.code`): `mfa_required` (401 on refresh of a session
that skipped the challenge), `mfa_enrolment_required` (403 on refresh and on every request except
`/auth/mfa/*`, `/auth/session`, `/auth/logout`, `/auth/logout-all` once the grace period ended,
also when switching into that organisation with `x-organization-id`), `step_up_required`,
`step_up_requires_mfa`, `invalid_mfa_code` (400), `invalid_or_expired_token` (400). A challenge
token allows `AUTH_MFA_MAX_ATTEMPTS` wrong codes; each wrong code also counts towards the account
lockout (five failures lock it for 15 minutes). A correct password does not clear that count
while the second factor is still pending (only a completed challenge does), and
`POST /auth/mfa/step-up` answers `423` `account_locked` while the account is locked.
1.0.0: when a stored MFA secret cannot be used (encryption key id changed, other key, or no key),
`/auth/mfa/verify`, `/auth/mfa/step-up`, enrolment (start and confirm, at login and signed in),
and recovery-code regeneration answer `503` `mfa_unavailable` with a fixed message (no key id or
error text); the attempt does not count towards the lockout and the challenge stays usable.

**Step-up.** Send the token from `POST /auth/mfa/step-up` as `X-Rudix-Step-Up`. It is single-use,
lives `AUTH_STEP_UP_TTL_SECONDS`, and is bound to the user and the session. Guarded routes: API
key create and rotate, service-account token create and rotate, `PATCH /team/members/{id}/role`,
custom role create/update/delete, role-matrix writes, SSO configuration writes and removal,
`PATCH /security/login-policy`, MFA disable and recovery-code regeneration, owner MFA reset,
deactivating, reactivating or removing a member, and setting a member's password. With
`AUTH_STEP_UP_MODE=mfa_enrolled` (default) only users with a factor step up; `required` refuses
users without one (`step_up_requires_mfa`); `off` disables it. Audit rows of guarded actions carry
`step_up: true`.

### SAML and SCIM (0.9.0)

R09-10. SSO routes moved to `app/interfaces/http/auth_sso.py`; paths and operations are
unchanged.

`GET /auth/sso/{organization_id}/initiate?next=/path` stores the AuthnRequest ID (single-use,
`SSO_SAML_REQUEST_TTL_SECONDS`, default 600) and redirects to the IdP with the HTTP-Redirect
binding (the request is now DEFLATE-compressed as the binding requires). `next` is reduced to
a safe relative path. 1.0.0: it is limited per client IP (before the configuration lookup) and
per organisation (before the request is stored), `SSO_INITIATE_RATE_LIMIT_PER_IP_PER_MINUTE`
(20) and `SSO_INITIATE_RATE_LIMIT_PER_ORG_PER_MINUTE` (300); a refusal answers `429`
`rate_limit_exceeded` with `Retry-After` and writes nothing.

`POST /auth/sso/{organization_id}/callback` validates the response before any user lookup:
signature by the organisation's configured IdP certificate (a certificate inside the
response is never trusted), exactly one unencrypted assertion, no duplicate IDs, success
status, issuer, destination, time window (`SSO_SAML_CLOCK_SKEW_SECONDS`, default 120),
audience, bearer recipient, `InResponseTo` (must answer a stored, unused request; without it
the response is IdP-initiated and allowed only with `SSO_SAML_ALLOW_IDP_INITIATED`), and
assertion replay. Answers:

| Case | Status | Body |
|---|---|---|
| Configuration missing or disabled | `404` | unchanged |
| Signatures required and no readable IdP certificate | `503` | `detail.code = "sso_certificate_missing"` |
| Any validation failure (including a missing or unreadable `SAMLResponse`) | `400` | `detail.code = "invalid_saml_response"`, generic message |
| Unknown user with auto-provisioning off | `403` | unchanged |
| Deactivated user | `403` | `detail.code = "sso_user_inactive"` |
| User not a member of the organisation | `403` | unchanged |
| Success (browser) | `302` | redirect without token (see *SSO callback redirects*) |
| Success (API client) | `200` | `AuthSessionResponse` |

The specific reason (for example `saml_audience_mismatch`, `saml_replay`) is only in the
`auth.sso.callback.failed` audit row and the `rudix_auth_sso_events_total{result,reason}`
metric; raw XML is never logged or returned. Sessions are opened with `auth_method=sso`
(never MFA-challenged) and users provisioned or signing in by SSO get `email_verified_at`.
1.0.0: the session records the SSO configuration's organisation and satisfies MFA only there;
after switching (`x-organization-id`) to another organisation that requires MFA past its grace
period, requests answer `403 mfa_enrolment_required`. Just-in-time users get
`provisioned_by = "sso"`. 1.0.0 (B2): signatures are verified with `signxml` and a
`ds:Signature` outside the Response or the Assertion is refused (`saml_signature_unexpected`);
when the user's account belongs to another organisation, the session answers
`403 sso_session_scope` in any organisation but the SSO one and on MFA enrolment, MFA removal,
recovery-code regeneration and `DELETE /me` (`SSO_RESTRICT_FOREIGN_IDENTITY_SESSIONS`).
`POST /team/members/{member_id}/set-password` answers `403` with
`{"code": "foreign_identity"}` when the member's account belongs to another organisation
(1.0.0, B2-13; `TEAM_RESTRICT_FOREIGN_IDENTITY_PASSWORD_SET`).
`POST /team/members/{member_id}/reactivate` follows the same rule, without a setting to turn it
off. It activates an account that `POST /team/members/{member_id}/deactivate` or SCIM switched
off, writes the audit event `team.member.reactivated`, and emails the member; for an active
member it changes nothing and answers `200`. The seat of a deactivated member was never free, so
it is refused only when the organisation is over its seat limit. Paused automations stay paused.
Members of a switched-off account have `status` `disabled` in the member list and its filter.

**Team members.** An account (`is_active`, name, password) counts in every organisation of the
person; a membership (role) counts in one.

- `POST /team/members/{member_id}/deactivate` switches the account off everywhere, so only the
  home organisation may do it, without a setting to turn the rule off. Every other organisation
  answers `403 foreign_identity` and can remove the member instead. It answers `409` when no
  other owner with an active account is left; the check covers the home organisation, so another
  organisation of the person may be left without an active owner. For an inactive member it changes nothing and
  answers `200`, without an audit event or email.
- `POST /team/members/invite` answers `409 already_member` for a member and changes neither role
  nor name; `PATCH /team/members/{member_id}/role` changes the role. While a person has not
  accepted yet, the same call with the same role sends a new invitation (`invited: false`). An
  existing account keeps its name; `name` is used only for a new account.
- Invite and role change: owners and administrators give every role except `owner`, which no
  request accepts. Anybody else with `team:manage` (through a custom role) gives only roles whose
  permissions they have themselves (`403 role_not_grantable`). A custom role of another
  organisation answers `404`.
- Changing a role, deactivating, reactivating, removing, and setting a password: owners act on
  everybody, administrators on everybody but owners, and anybody else with `team:manage` only on
  members whose permissions they have themselves (`403 member_not_manageable`). Only owners reset
  MFA.
- `GET /team/members`: `total` and the pages follow the `status` filter (`active`, `invited`,
  `disabled`). `invited` ends when the invitation is accepted, or when the account gets a password
  or signs in with SSO.
- `POST /auth/login` answers for a deactivated account as for a wrong password (`401`, and `423`
  after five attempts). The audit event `auth.login.failed` has the reason `user_inactive`. SSO
  (`403 sso_user_inactive`), the second step (`400 invalid_or_expired_token`) and refresh (`401`)
  do not open a session either.

`GET /admin/sso` and `PUT /admin/sso` add `certificate_status` (`missing`, `configured`,
`invalid`), `certificate_count`, and `signature_required`. `PUT` refuses an unreadable
`idp_certificate` with `422 detail.code = "sso_certificate_invalid"` and keeps the stored
certificate when the request carries none (the certificate is never returned). Metadata
import keeps every signing certificate.

SCIM (`/scim/v2`, SCIM bearer token):

- `id` is the Rudix user id; `GET/PUT/PATCH/DELETE /Users/{id}` also resolve an `externalId`
  for older links. Lookups are scoped to users whose home organisation is the token's
  organisation and who hold a membership there; any other user answers `404`.
- `GET /Users?filter=` supports `userName eq`, `externalId eq`, `emails.value eq`, and
  `emails[type eq "work"].value eq` (attribute and operator case-insensitive); anything else
  answers `400 scimType: invalidFilter` (before, it listed every user). `startIndex` is at
  least 1, `count` at most 200, `totalResults` counts the filtered set.
- `PATCH` supports `add`, `replace`, `remove` (any case), string booleans, the paths
  `active`, `displayName`, `name.givenName`, `name.familyName`, `userName`, `externalId`,
  `emails[type eq "work"].value`, and operations without a path; unknown paths answer
  `400 invalidPath`, removing a required attribute `400 mutability`.
- An address used by another user answers `409 scimType: uniqueness`, also when two concurrent
  requests claim the same address (1.0.0: the unique index decides; before, the second answered
  500).
- Every error, including `401`, uses `urn:ietf:params:scim:api:messages:2.0:Error` with
  `application/scim+json`; request bodies may be sent as `application/scim+json`.
- Discovery: `GET /ServiceProviderConfig`, `/ResourceTypes`, `/ResourceTypes/User`,
  `/Schemas`, `/Schemas/{id}` (User only). `GET /Groups` answers a SCIM `404`.
- Deactivation (`DELETE`, or `active=false` by PATCH or PUT) revokes every session of the
  user (`revoked_reason = "scim_deprovisioned"`); `POST /auth/token/refresh` refuses inactive
  users with `401` and revokes their sessions.

## Error format

Every error response (HTTP errors, request validation failures, and unhandled exceptions) uses
one envelope:

```json
{
  "error": {
    "code": "DOCUMENT_NOT_FOUND",
    "message": "Document not found",
    "request_id": "0b9f6c1e-6a52-4a52-9f0c-3e1f6f7a1a11",
    "details": null
  },
  "detail": "Document not found"
}
```

- `error.code` is a stable machine-readable code. It is resolved from, in order: a structured
  `detail` that already carries `code` or `error` (kept verbatim, for example
  `rate_limit_exceeded`, `plan_limit_exceeded`), the registry of frequent messages in
  `backend/app/core/error_codes.py` (for example `DOCUMENT_NOT_FOUND`, `INVALID_CURSOR`,
  `CURSOR_SORT_UNSUPPORTED`), and a status fallback: `400 BAD_REQUEST`, `401 UNAUTHENTICATED`,
  `403 FORBIDDEN`, `404 NOT_FOUND`, `409 CONFLICT`, `413 PAYLOAD_TOO_LARGE`,
  `422 VALIDATION_ERROR`, `429 RATE_LIMITED`, `500 INTERNAL_ERROR`, `501 NOT_IMPLEMENTED`,
  `503 SERVICE_UNAVAILABLE`.
- `error.request_id` echoes `X-Request-ID` (or the generated id) and is also returned as a response
  header. Quote it when reporting a problem.
- `error.details` carries structured detail: the validation error list for `422`, the structured
  object for dict details, otherwise `null`.
- `detail` is a compatibility alias with exactly the value the API returned before the envelope
  existed (string, validation list, or structured object). It is deprecated (`deprecated: true`
  in the public document) and kept for all of `/api/v1`; it is removed only in `/api/v2`. New
  clients should read `error`.
- Response headers set by the failing handler (`WWW-Authenticate`, `Retry-After`,
  `X-RateLimit-*`) are preserved.
- Unhandled exceptions return `500` with `INTERNAL_ERROR` and a generic message. Exception text and
  stack traces are never returned; they are logged server-side and reported to Sentry.

### Chat error codes

Since `0.5.0` every error the chat routes (`/chat/*`, `app/interfaces/http/chat*.py` and the
chat pipeline) raise has its own code; none falls back to the status code
(`tests/test_chat_error_codes_registry.py` checks every raise site). The lower-snake codes are
structured details that existed before the registry and are not renamed: codes are a public
contract.

| Status | `error.code` | When |
|---|---|---|
| 403 | `plan_limit_exceeded` | The organisation's question quota is used up (`POST /chat`, WebSocket). |
| 403 | `NO_ACTIVE_ORGANIZATION_CONTEXT_FOR_PRINCIPAL`, `PRINCIPAL_IDENTITY_CONTEXT_IS_INVALID` | The principal has no usable organisation or user id. |
| 403 | `SHARE_LINK_PASSWORD_REQUIRED` | A password-protected answer share was opened without the right password. |
| 403 | `SHARE_LINK_USER_NOT_ALLOWED` | The viewer is not in the answer share's allowed-users list. |
| 404 | `document_not_found` | `POST /chat` names a document the caller cannot see. |
| 404 | `chat_session_not_found` | `POST /chat` names a malformed, foreign, or unknown session. |
| 404 | `CHAT_SESSION_NOT_FOUND` | Session, message-list, share, and feedback routes with an unknown session. |
| 404 | `message_not_found`, `trust_metadata_not_available` | `GET /chat/messages/{id}/trust-metadata`. |
| 404 | `MESSAGE_NOT_FOUND`, `FEEDBACK_NOT_FOUND` | Feedback and answer-share routes. |
| 404 | `SHARE_NOT_FOUND` | Revoking an unknown session or answer share. |
| 404 | `SHARE_LINK_NOT_FOUND_EXPIRED_OR_REVOKED` | `GET /chat/shared/{token}`, `GET /chat/answer-shared/{token}`. |
| 422 | `CHAT_SHARE_LIMIT_REACHED`, `ANSWER_SHARE_LIMIT_REACHED` | More than 10 active share links per session or per answer. |
| 422 | `SHARE_ALLOWED_USER_IDS_REQUIRED` | `access_mode = "specific_users"` with an empty `allowed_user_ids`. |
| 429 | `rate_limit_exceeded` | Chat rate limit (`Retry-After` is set). |
| 429 | `provider_busy` | The organisation's concurrent LLM call limit stayed reached (`POST /chat`, WebSocket; R05-06). |
| 500 | `chat_persistence_failed` | The answer could not be saved. |
| 501 | `CHAT_MESSAGE_CREATE_NOT_IMPLEMENTED` | Deprecated `POST /chat/sessions/{id}/messages`. |
| 503 | `retrieval_failed`, `generation_failed`, `prompt_template_unavailable` | Retrieval, the model provider, or the prompt template is unavailable. |
| 503 | `chat_websocket_disabled`, `ws_ticket_unavailable` | `POST /chat/ws-ticket` when WebSocket chat or the ticket store is off. |

The activity-step details `No relevant answer found`, `No indexed files found`, and
`Request could not be processed` are registered too (`NO_RELEVANT_ANSWER_FOUND`,
`NO_INDEXED_FILES_FOUND`, `REQUEST_COULD_NOT_BE_PROCESSED`), so a client that shows them can map
them the same way.

## Pagination

List endpoints keep `limit`/`offset` paging. Since `0.4.0` the endpoints below also accept a
keyset cursor: the next page starts after the last row of the previous one, so the database
does not read and discard the `offset` rows before it (R04-04).

| Endpoint | Cursor order |
|---|---|
| `GET /chat/sessions` | `updated_at` desc, `id` desc |
| `GET /chat/sessions/{session_id}/messages` | `created_at` asc, role (user before assistant), `id` asc; reversed with `order=desc` |
| `GET /documents` | `created_at` (direction from `sort_order`), `id` desc; only with `sort_by=created_at` |
| `GET /notifications` | `created_at` desc, `id` desc |
| `GET /admin/audit-logs` | `created_at` desc, `id` desc |
| `GET /admin/webhooks/{webhook_id}/deliveries` | `created_at` desc, `id` desc |

Contract:

- Every response of these endpoints carries `next_cursor` (string or `null`). It is `null` on
  the last page. Pass it back unchanged as `?cursor=...` with the same filters and sort to get
  the next page. The first page needs no cursor, so a client can start with `offset=0` and
  follow `next_cursor`.
- Cursors are opaque: base64url-encoded, versioned, and bound to the endpoint's sort order.
  Do not build or parse them. A cursor carries only the sort-key values of the last row; the
  organization and user filters are always applied on the server, so a cursor from one
  organization returns nothing from it when used by another.
- `include_total` controls the `total` count query. It defaults to `true` without a cursor
  (the behaviour before `0.4.0`) and to `false` with a cursor; when it is `false`, `total` is
  `null`. `GET /notifications` always returns `unread_count`. `GET
  /admin/webhooks/{webhook_id}/deliveries` has no count query: its `total` is the number of
  items in the page, as before, and it now accepts `limit` (1 to 200, default 50).
- `offset` keeps working. A cursor together with `offset > 0` is rejected.
- `GET /chat/sessions` orders by `updated_at`: a session that changes between two requests
  moves to the top, so a cursor walk can skip or repeat it.
- On `GET /documents` and `GET /collections/{collection_id}/documents`, access is checked
  before the page is cut, so pages are full and `total` counts the documents the caller may
  see. Deleted documents are never listed or counted. Above 5000 matching documents the check
  runs per page instead: a page can then hold fewer than `limit` items and `total` is `null`
  on `GET /documents`. Above the same
  bound the document counts of a collection are those of the whole collection.
- Since `1.0.0` (R10-01) `GET /collections` and `GET /collections/{collection_id}/documents`
  also echo the request's `limit` and `offset`, as the documents and chat session lists do.
  They stay offset-only (no cursor).

Errors (HTTP `400`):

| `detail` | Cause | `error.code` |
|---|---|---|
| `Invalid pagination cursor` | Malformed, tampered, wrong version, or from another sort order | `INVALID_CURSOR` |
| `Cursor pagination requires sort_by=created_at` | `GET /documents` with a cursor and another `sort_by` | `CURSOR_SORT_UNSUPPORTED` |
| `Cursor pagination cannot be combined with offset` | `cursor` with `offset > 0` | `BAD_REQUEST` (status fallback) |

A `cursor` longer than 1024 characters fails request validation (`422`).

The admin exports `GET /admin/usage/export` (at most 50,000 rows) and
`GET /admin/audit-logs/export` (at most 10,000 rows) stream their body with the row limit
applied in SQL. The CSV and JSON bytes are the same as before. Headers are sent before rows are
read, so a database failure during an export cuts the body short instead of returning an
error status; the failure is logged as `admin.export.streamed` with `status=failed`.

## Quotas and plan limits

- Usage counters are kept per organization and quota type. Each increment runs as one atomic
  database upsert, so concurrent requests never lose updates.
- Windowed quotas (`per_minute`, `per_hour`, `per_day`, `per_month`) reset once per window. The
  reset is a conditional update that only matches an expired row, so concurrent requests cannot
  reset the same window twice. Quotas with `reset_window: none` are permanent caps and never reset.
- Known limit: the quota check and the usage increment are separate steps in a request, so a
  burst of concurrent requests can overshoot a hard limit by the number of requests in flight.
  Closing this gap is Planned (not implemented); no version is assigned.
- When a hard limit would be exceeded, the API returns HTTP `403` with
  `detail.code = "plan_limit_exceeded"` and safe metadata: `quota_type`, `current_value`,
  `requested_amount`, `soft_limit`, `hard_limit`, `reset_window`, `next_reset_at`, `retryable`,
  and `action`.

Plan stage limits (0.9.0, R09-09). `PATCH /admin/quotas/policy` takes an additive
`stage_limits` field (owner or admin): a mapping of optional chat stages that call a model
(`query_rewriting`, `rerank`, `conflict_detection`, `grounded_verification`,
`planner_critic_refiner`, `tree_search`, `graph_rag`, `chat_tool_orchestration`) to `true`
(allowed) or `false` (excluded). Omitting the field keeps the stored value, `null` allows every
stage (the default and the behaviour before 0.9.0), a missing key means allowed, and a mapping
replaces the stored one. An unknown stage answers `422` with `error.code = "unknown_stage"`
and `details.unknown_stages` / `details.allowed_stages`; a non-boolean value answers
`422 VALIDATION_ERROR`. `GET` and `PATCH` return `stage_limits` (`null` when unset) and the
change log snapshots it. Billing plan changes write the plan's `stage_limits` the same way. An
excluded stage never runs and never incurs its cost, whatever feature flags, RAG profiles, or
AI response policies say (an AI policy that forces grounded verification included); the
answer lists it in `trust_metadata.stage_skips` with reason `plan_excluded`.

## Billing and payments

0.9.0 (B1, R09-03). One payment provider, Stripe, sits behind a provider-neutral port
(`app/domains/billing/providers/`). `BILLING_PROVIDER=none` (the default) keeps the earlier
behaviour exactly: plans are assigned by hand through the quota policy, invoices are derived
from usage, and `POST /billing/portal-session` returns the app's own settings URL. Rudix never
handles card data: customers pay on Stripe's hosted Checkout and manage payment methods in the
hosted Customer Portal.

Pinned Stripe API version: `STRIPE_API_VERSION=2024-06-20` (sent as `Stripe-Version` on every
call). The proration preview uses `GET /v1/invoices/upcoming` and the subscription's
`current_period_start`/`current_period_end`, both documented for that version; changing the
pinned version needs those calls re-checked.

| Method | Path | Permission | Notes |
|---|---|---|---|
| `GET` | `/billing/plans` | `billing:view` | Active catalogue plans (`billing_plans`), display prices, `purchasable_intervals` for the configured provider; never calls the provider. |
| `GET` | `/billing/subscription` | `billing:view` | `{provider, payments_enabled, subscription}`; `subscription` is `null` without a provider or a subscription. |
| `POST` | `/billing/checkout-session` | `billing:manage` | Body `{plan_key, interval: "month"\|"year"}`; `Idempotency-Key` required. Returns `{session_id, url}`; `url` is always `https` (hosted Checkout). |
| `POST` | `/billing/subscription/preview-change` | `billing:manage` | Body `{plan_key, interval}`; returns `currency`, `amount_due_minor`, `proration_minor`, `next_billing_at` (amounts in the currency's minor unit). |
| `POST` | `/billing/subscription/change` | `billing:manage` | Body `{plan_key, interval}`; `Idempotency-Key` required; proration by `BILLING_PRORATION_BEHAVIOR`. Returns the subscription. |
| `POST` | `/billing/subscription/cancel` | `billing:manage` | Optional body `{at_period_end: true}` (default); `false` cancels at once. Optional `Idempotency-Key`. |
| `POST` | `/billing/subscription/resume` | `billing:manage` | Undo a cancel at period end. Optional `Idempotency-Key`. |
| `POST` | `/billing/webhooks/{provider}` | none (signature) | Public; see the webhook contract below. |

With a provider configured and a provider customer for the organisation, the existing routes
change source: `GET /billing/plan` reports the subscription's plan, status, interval, and
renewal date; `GET /billing/invoices` lists `billing_invoices` (amounts converted from minor
units, `download_url` is the hosted invoice URL; drafts are hidden); `GET/PATCH /billing/contact`
read and update the provider customer (name, email, address; `tax_id` and payment fields are
never sent); `POST /billing/portal-session` returns a Customer Portal URL (the settings tab's
**Manage payment method** action). Usage and quotas are
always usage-derived.

**Idempotency-Key.** 8-128 characters from `A-Z a-z 0-9 _ . : -`. Missing on checkout or change:
`400 {"code": "idempotency_key_required"}`; malformed: `400 {"code": "invalid_idempotency_key"}`.
The key is namespaced by organisation before it reaches the provider, so a retried request
never creates a second checkout session or plan change.

**Error codes.** `409 payments_not_configured` (provider `none`; never `501`),
`409 subscription_exists` (checkout while a live subscription exists),
`409 no_active_subscription`, `409 plan_unchanged`, `409 subscription_not_canceling`,
`409 no_billing_customer`, `404 billing_plan_not_found` (unknown or inactive plan),
`400 plan_interval_unavailable`, `400 provider_rejected`, `502 provider_unavailable`,
`503 provider_rate_limited`. Provider response bodies are never returned or logged.

**Webhook contract** (`POST /billing/webhooks/stripe`):

- `404 unknown_billing_provider` unless the path names the configured provider.
- The raw body (at most 1 MiB, else `413 payload_too_large`) is verified before it is parsed:
  `Stripe-Signature` `t` and every `v1`, HMAC-SHA256 of `"{t}." + body` under
  `STRIPE_WEBHOOK_SECRET` or `STRIPE_WEBHOOK_SECRET_PREVIOUS`, constant-time compare.
  Failures answer `400 invalid_signature`; a timestamp more than
  `BILLING_WEBHOOK_TOLERANCE_SECONDS` (300) away from now answers `400 stale_timestamp`; a signed
  body that is not a readable event answers `400 invalid_payload`.
- Every event is recorded once in `billing_webhook_events` (unique `provider, event_id`, payload
  SHA-256 only). Answer `200 {"received": true, "status": ...}` with status `processed`,
  `ignored` (unknown type, unresolved organisation, or older than the stored state),
  `duplicate`, or `rejected` (the event names another organisation than the stored customer
  mapping: recorded `failed` with `org_mismatch`).
- `500 webhook_processing_failed` when processing fails; the event is marked `failed` and the
  provider's retry processes it again. Concurrent retries of a `failed` event serialise on its row
  (`SELECT ... FOR UPDATE`): one applies it, the other answers `duplicate`. A failure that
  loses a race to a delivery that already finished the event leaves it `processed`.
- Handled types: `checkout.session.completed`, `customer.subscription.created|updated|deleted`,
  `invoice.paid`, `invoice.payment_failed`, `invoice.finalized`.

**Effects.** An `active` or `trialing` subscription writes its plan's `quota_limits` and
`stage_limits` to the organisation's quota policy with change note `billing:<plan_key>`
(overrides are untouched; nothing is written when the policy already matches). A failed payment
sets `past_due` and `grace_until = now + BILLING_GRACE_PERIOD_DAYS`; a paid invoice clears it.
After the grace period, or when a subscription ends, `BILLING_FALLBACK_PLAN_KEY`'s limits apply
(unset: limits stay). Invoice events on a `canceled` subscription only record the invoice; the
subscription stays `canceled`. Beat task `billing.reconcile_subscriptions` re-reads
subscriptions not synced within `BILLING_RECONCILE_INTERVAL_SECONDS` and repairs missed
webhooks for subscriptions Rudix already knows (a subscription whose every webhook was lost has
no local row and is not discovered). For `checkout.session.completed` the subscription is
fetched from the provider before any database work, so a duplicate delivery repeats that read.
1.0.0: a failed reconcile attempt keeps the subscription out of the queue for one interval
(`reconcile_attempted_at`), so failing subscriptions no longer starve the rest. Event rows in
`billing_webhook_events` older than `BILLING_WEBHOOK_EVENT_RETENTION_DAYS` (default 90, minimum
7) are deleted daily by `billing.purge_webhook_events`; a replay of a purged event that is older
than the stored subscription state is still answered `ignored`.

## Health

### GET `/health`

Response:

```json
{
  "status": "ok",
  "timestamp": "2026-05-07T10:00:00Z",
  "dependencies": {},
  "failed_dependencies": []
}
```

### GET `/status`

Returns the public Rudix service status snapshot used by the public `/status`
marketing page.

- Does not require authentication.
- Returns public-safe component, incident, maintenance, and recent-history data.
- Omits tenant identifiers, internal hostnames, logs, and dependency details.
- Can source incident data from the organization named by
  `PUBLIC_STATUS_ORGANIZATION_SLUG` when configured.

Response:

```json
{
  "generated_at": "2026-06-20T10:00:00Z",
  "overall_status": "operational",
  "headline": "All systems operational",
  "summary": "Rudix services are operating normally.",
  "components": [
    {
      "key": "api",
      "label": "API",
      "status": "operational",
      "summary": "Rudix services are operating normally.",
      "affected_services": [],
      "updated_at": null
    }
  ],
  "current_incidents": [],
  "scheduled_maintenance": [],
  "recent_history": [],
  "uptime_notice": "Status updates are published for transparency and do not imply an SLA unless one is explicitly contracted."
}
```

### GET `/ready`

Checks PostgreSQL, Redis, RabbitMQ, object storage, Qdrant, and OpenAI configuration. The object
storage is reported as `object_storage`. The key `minio` is deprecated: it repeats the same result, also in
`failed_dependencies`, for monitors that read it.

- Returns `200` when all checks pass.
- Returns `503` when one or more checks fail.

Response:

```json
{
  "status": "degraded",
  "timestamp": "2026-05-07T10:00:00Z",
  "dependencies": {
    "postgres": {
      "ok": false,
      "detail": "postgres_unreachable",
      "metadata": { "dsn": "postgresql+asyncpg://db:5432/rag_app" }
    },
    "redis": {
      "ok": true,
      "detail": null,
      "metadata": { "url": "redis://redis:6379/0" }
    },
    "rabbitmq": {
      "ok": true,
      "detail": null,
      "metadata": { "url": "amqp://rabbitmq:5672//" }
    },
    "object_storage": {
      "ok": true,
      "detail": null,
      "metadata": { "endpoint": "http://seaweedfs:8333", "bucket": "documents" }
    },
    "qdrant": {
      "ok": true,
      "detail": null,
      "metadata": { "url": "http://qdrant:6333", "collection": "documents" }
    },
    "openai_config": {
      "ok": true,
      "detail": null,
      "metadata": {
        "api_key_set": true,
        "embedding_model": "text-embedding-3-small",
        "llm_model": "gpt-5.4-mini"
      }
    }
  },
  "failed_dependencies": ["postgres"]
}
```

**Status page probes (1.0.0, off by default).** With `STATUS_PAGE_PROBES_ENABLED=true`, the beat
task `ops.status_page.probe` stores the result of the `GET /ready` dependency checks in Redis,
and `GET /status` shows each mapped component as the worse of its incident-derived state and the
probe-derived state while that result is younger than `STATUS_PAGE_PROBE_STALE_SECONDS`.
`api` follows the database; `documents` follows the database, object storage, queue, and vector
store; `answering` (Retrieval and chat) follows the database and the vector store. `web_app` and
`integrations` follow incidents only. A stale or missing result changes nothing, and a
maintenance incident keeps its precedence. The response shape is unchanged and still carries no
dependency names or details. See docs/12, "Status page probes (1.0.0)".

### POST `/contact`

Accepts validated submissions from the public `/contact` marketing form.

- Does not require authentication.
- Applies a public Redis-backed IP rate limit using `RATE_LIMIT_CONTACT_REQUESTS`.
- Persists every valid submission in `contact_submissions` before attempting
  email delivery.
- Sends the notification to `CONTACT_RECEIVER_EMAIL` through the configured
  transactional email provider when `EMAIL_ENABLED=true`.
- Uses the submitter email as `reply_to`; provider `from` stays controlled by
  `EMAIL_FROM_ADDRESS`.
- Does not persist CAPTCHA tokens or honeypot values.
- Returns safe provider-independent errors: `503` when delivery is not
  configured, `502` when provider delivery fails, and `429` when rate-limited.

Request:

```json
{
  "full_name": "Alex Rivera",
  "work_email": "alex@example.com",
  "company": "Acme Legal",
  "role_title": "Head of Knowledge",
  "use_case": "Legal document Q&A",
  "team_size": "51-250",
  "message": "We want a demo focused on citations and governance.",
  "consent_accepted": true,
  "captcha_token": "optional-provider-token",
  "source": "public_contact_page"
}
```

Response:

```json
{
  "submission_id": "0b8c8d4e-2b7f-49f5-94af-62d3b8307f3e",
  "status": "received",
  "email_status": "sent"
}
```

## Documents

### POST `/documents/upload`

Upload a document.

Request:

```http
multipart/form-data
file=<PDF|TXT|DOCX>
language=<en|de|es|fr>
```

Response:

```json
{
  "document_id": "uuid",
  "filename": "policy.pdf",
  "status": "uploaded",
  "queue_status": "queued",
  "checksum": "<sha256-hex>",
  "message": "Document uploaded and queued for processing."
}
```

Backend actions:

1. Verify token.
2. Enforce role check and upload rate limit.
3. Validate file extension and MIME type.
4. Validate file size and reject empty payloads.
5. Compute SHA-256 checksum.
6. Scan upload bytes with ClamAV (`clamd` INSTREAM) before persistence.
7. If scan status is `infected`, return `422` with safe message `File failed security scan`, emit structured log, and write audit action `document.upload.rejected_malware`.
8. If scanner is unavailable:
   - When `MALWARE_SCAN_REQUIRED=true`, fail closed with `503` and safe message `File security scan unavailable`.
   - In non-production only, bypass is allowed when `MALWARE_SCAN_BYPASS_ON_UNAVAILABLE=true` and unavailability category is transient.
9. Generate a `document_id` and object key: `uploads/{organization_id}/{user_id}/{document_id}.{ext}`.
10. Upload to object storage.
11. Insert `documents` row with status `uploaded`, bucket/object key, and checksum.
12. Publish `documents.process` task with `document_id`, `organization_id`, `user_id`, and `request_id`.
13. Worker extracts text by file type and normalizes page text (null-byte/control-char cleanup and whitespace normalization).
14. Worker stores `document_pages(page_number, text, char_count)` with page boundaries preserved.
15. Worker chunks cleaned pages with configured token size/overlap and stores `document_chunks` metadata (`page_number`, `chunk_index`, `token_count`, `embedding_model`, `index_version`).
16. If chunk windows span page boundaries, chunk `page_number` is attributed to the dominant page in the window. A citation shows the page its quote stands on, which is found when the answer is built.
17. Worker generates embeddings for all chunks in provider-safe batches using the configured embedding model.
18. Transient embedding provider failures are retried with backoff; permanent embedding failures mark document `failed`.
19. Worker upserts embeddings to Qdrant in batches using deterministic UUIDv5 point IDs derived from `{document_id}:{index_version}:{chunk_index}`.
20. Qdrant payload includes filter/citation fields: `organization_id`, `user_id`, `document_id`, `chunk_id`, `filename`, `file_type`, `page_number`, `chunk_index`, `text`, `embedding_model`, `index_version`.
21. Worker records embedding usage telemetry (`input_tokens`, `latency_ms`, approximate `cost_usd`) in `usage_events` for downstream billing/analytics integration.
22. On successful extraction/chunking/embedding/index upsert, document status becomes `indexed`; empty/malformed extraction marks document `failed`.
23. Worker logs cleaning/chunking/embedding stats (`cleaning_*`, `chunk_count`, `index_version`, `embedding_*`) for pipeline observability.
24. Worker persists `pipeline_runs` + `pipeline_events` rows for node-level lifecycle visibility (`extract`, `index_cleanup`, `chunk`, `embed`, `index`).
25. Event payloads store sanitized previews (`inputs`, `outputs`, `config`, `logs`, `error_details`) and redact secret-like fields.
26. Terminal failures persist a safe `error_message` and structured `error_details` for frontend status polling.

Queue publish failure behavior:

- Upload remains persisted with document status `uploaded` so processing can be retried.
- API returns `503` with a safe enqueue-failure message.

Security scan failure behavior:

- Malware detection returns `422` and does not persist the object or document row.
- Scan-unavailable failures use safe `503` responses when required mode is enabled.
- Audit metadata remains safe-only (`filename`, `file_type`, `file_size_bytes`, `checksum`, scanner fields, request/user/org IDs).

Duplicate policy:

- Duplicate uploads are currently accepted as separate documents. Each upload gets a new `document_id` and object key even when checksum matches a previous upload.

### GET `/documents`

## Enterprise Graph

When `enterprise_graph_enabled=true`, the backend exposes admin-only graph
operations under `/admin/graph` for owners and admins.

Member-facing graph explorer reads are exposed separately under `/graph`.
These routes are organization-scoped, read-only, and return `503` with the
safe detail `enterprise_graph_unavailable` when the graph layer is disabled or
Neo4j is not reachable.

### Graph explorer

- `GET /graph/entities` searches evidence-backed entities with `query`,
  `entity_type`, `min_confidence`, `source_document_id`, `source_connector`,
  `rel_type`, `relationship_direction`, `skip`, and `limit` filters. Since 1.4.0
  (R14-07) `query` goes through the `entity_name_ft` full-text index (each term as a
  prefix), falling back to a substring match when the index finds nothing or is missing
  (`GRAPH_ENTITY_LOOKUP_MODE=contains` keeps the substring match only; docs/21).
- `GET /graph/entities/{entity_id}` returns entity detail with aliases,
  evidence links, relationships, connected documents, connected entities, and
  summary counts.

Aliases, evidence, connected documents and quoted relation properties are limited to documents the
caller may open; `GET /graph/documents/{document_id}/insights` answers 404 for other documents.

Both endpoints require an authenticated principal, enforce organization scope,
and only return graph records derived from evidence-backed sources.

### Graph health and consistency

- `GET /admin/graph/health` returns the enabled state, connection status, and
  safe configuration metadata (never credentials or URIs with auth).
- `include_consistency=true` (default `false`, 1.4.0) adds `consistency`: counts
  of duplicate node keys per label, orphans (`chunks_without_document`,
  `aliases_without_entity`, `chunks_without_edges`), and
  `cross_organization_edges`, with `checked`, `consistent`, and a safe `detail`.
  It always runs for the caller's organization only and is skipped (`null`) when
  the graph is not connected. Counts only; no ids, names, or text. The check
  runs 12 queries in sequence, each bounded by `NEO4J_QUERY_TIMEOUT_SECONDS`, so
  the worst-case latency is 12 times that timeout; the default call
  (`include_consistency=false`) is unaffected. The scoped cross-organization
  count is anchored on keyed labels (see docs/21, consistency check).

### Relation provenance

- `POST /admin/graph/evidence` creates evidence links for entity provenance.
- `GET /admin/graph/documents/{document_id}/provenance` returns document-level
  evidence chains.
- `GET /admin/graph/entities/{entity_id}/citations` returns citation-ready
  evidence for an entity.

### Relation management

- `GET /admin/graph/relations` lists relations with optional `status`,
  `rel_type`, `workspace_id`, and `min_confidence` filters.
- `POST /admin/graph/relations` creates evidence-backed relations only.
- `GET /admin/graph/relations/{relation_id}` fetches a single relation.
- `PATCH /admin/graph/relations/{relation_id}/status` updates review state.
- `DELETE /admin/graph/relations/{relation_id}` deletes a relation by stable id.

### Reference candidates (1.4.0)

References found in document text (R14-05), for owners and admins; organization-scoped, a
candidate of another organization is `404 reference_not_found`; `503 enterprise_graph_disabled`
when the graph is off.

- `GET /admin/graph/reference-candidates?status=pending|resolved|approved|rejected&limit=&offset=`
  lists references (`limit` 1 to 100, default 50; `status` default `pending`). Each item has
  `id`, `status`, `match_kind`, `confidence`, `candidate_count`, `anchor` (at most 200
  characters), `page_number`, source and target document ids and file names. Response:
  `{items, total, limit, offset}`. No document text.
- `POST /admin/graph/reference-candidates/{id}/decision` with `{"decision": "approve" | "reject"}`
  decides a pending candidate (`409 reference_already_decided` otherwise). Approving makes it a
  `REFERENCES` edge and rejects the other pending targets of the same mention. Response:
  `{candidate, closed_siblings}`.

### Document relations (1.4.0)

Related documents (R14-08), read from PostgreSQL (`DOCUMENT_RELATIONS_ENABLED`, default on; Neo4j is
not needed). Requires the `graph:view`
permission and view access to the document (policy engine; a document the caller cannot view
is `404 Document not found`). Every document in a response is one the caller may view: the
readable set is a predicate of the graph traversal, and a graph document unknown to Postgres
in the caller's organization is dropped. `503 enterprise_graph_disabled` when relations are off,
`503 enterprise_graph_unavailable` when it cannot be read; an unsupported `types` value or the
same document twice is `422 invalid_relation_request`. `types` repeats
(`?types=REFERENCES&types=SIMILAR_TO`) and defaults to all document-to-document types
(`SUPERSEDES`, `VERSION_OF`, `AMENDS`, `DUPLICATE_OF`, `NEAR_DUPLICATE_OF`, `PART_OF`,
`REFERENCES`, `SHARES_IDENTIFIER`, `SIMILAR_TO`, `SHARES_ENTITY`, `CO_CITED_WITH`; the last three
need Neo4j). Responses hold ids, file names, scores and a short anchor
(at most 200 characters), never chunk text.

- `GET /documents/{id}/relations?types=&limit=&offset=` returns `{document_id, groups, count,
  limit, offset, has_more}`. `groups` are per relation type (strongest type first) with
  `items`: `document {document_id, filename, file_type}`, `relation_type`, `relation_id`,
  `direction` (`out` when this document is the relation's start), `reason` (a stable code such
  as `supersedes`, `superseded_by`, `references`, `referenced_by`, `similar_content`,
  `shares_entities`, `amends`, `amended_by`, `part_of`, `has_part`, `same_number`), `source`, `confidence`, `score`, `updated_at` and `evidence` (`anchor`,
  `match`, `page_number`, `reviewed`, `similarity`, `overlap`, `entity_count`,
  `shared_entity_ids` up to 10, `count`). `limit` 1 to 50 (default 20), `offset` 0 to 200;
  results beyond `GRAPH_RELATION_QUERY_MAX_LIMIT` are not reachable, so `has_more` is `true`
  only when a further page can actually be fetched within that cap.
- `GET /documents/{id}/relations/graph?types=&depth=&limit=` returns `{document_id, depth,
  nodes, edges}` for one or two hops (`depth` 1 to 2, `limit` 1 to 50 nodes). Nodes carry
  `document`, `hops`, `score`, `is_seed`; edges `relation_type`, `relation_id`,
  `from_document_id`, `to_document_id`, `reason`, `source`, `confidence`, only between returned
  nodes.
- `GET /documents/relations/path?from_document_id=&to_document_id=&max_hops=&types=` returns
  `{from_document_id, to_document_id, found, hops, documents, edges}`: the shortest path of at
  most `max_hops` (1 to 3, default 3) over readable documents; `found=false` when there is none.
  Both ends must exist and be viewable, else `404 Document not found` (it does not say which).
  A caller without the permission gets `403`.
- `GET /admin/graph/relations/status` (owner or admin) returns `{graph_status: ok|unavailable,
  relations_by_type, relations_total, last_relation_change_at, documents {completed, partial,
  failed, skipped, not_synced}, failures, backfill}`; `documents` counts indexed documents by their last
  relation sync outcome, and `failures` is failed plus partial. An unreadable graph gives
  `graph_status=unavailable` and empty counts, not an error.
- `POST /admin/graph/relations/backfill` (owner or admin) queues the backfill and returns
  `202 {job_id, status: "queued"}`; the action is audit-logged
  (`admin.graph.relations.backfill_started`). The job queues a debounced relation sync for the
  organization's indexed documents in batches of `GRAPH_BACKFILL_BATCH_SIZE`, resumable from a
  cursor, with `GRAPH_BACKFILL_DELAY_SECONDS` between batches. The status endpoint reports the
  latest job of the organization in `backfill` (`null` when none, or after
  `GRAPH_BACKFILL_PROGRESS_TTL_SECONDS`): `{job_id, status: running|completed, documents_total,
  documents_processed, batches, started_at, updated_at, finished_at}`. Counts and timestamps
  only. The progress sits in Redis and is best effort: a Redis outage never fails the job, the
  status then shows `backfill: null`. The `documents` counts (`not_synced` falling) are the
  durable progress.

Use in chat, agents and the UI (1.4.0, R14-09):

- Chat trust metadata (`GET /chat/messages/{id}/trust-metadata`, and the `trust_metadata` of a
  chat response) has `related_sources` (`null` when relations changed nothing):
  `{applied, unavailable, added_chunk_count, superseded_document_ids, injection_dropped_count,
  copies_removed_count, outdated, sources}`; `outdated` names each source with a newer version:
  `{document_id, filename, current_document_id, current_filename, removed}` (`removed`: the old
  text left the context); each source is `{document_id, filename,
  related_to_document_id, relation_type, reason, chunk_ids, successor}` with the same reason
  codes as above. `unavailable=true` means the graph could not be read or the stage failed or
  ran out of budget; the answer is still produced from the normal context. Answers stored
  before 1.4.0 have `related_sources: null`.
- Agent tools `get_related_documents` and `explain_relation` (read-only, surfaces `api` and
  `mcp`, capability `documents.read`; see docs/13). They apply the same rules as the endpoints
  above (`graph:view`, view access to the given documents, readable-set traversal). A disabled
  or unreadable graph is `tool_unavailable` ("Tool is unavailable.", retryable); a document the
  caller may not view is `authorization_failed`, as if missing.

### Entity canonicalization

- `GET /admin/graph/entities/{entity_id}/aliases` lists alias/source-mention
  records for a canonical entity.
- `GET /admin/graph/entity-resolution/candidates` lists likely matches for
  review using org-scoped entity resolution heuristics.
- `POST /admin/graph/entity-resolution/merge` records a manual merge decision.
- `POST /admin/graph/entity-resolution/split` records a manual split decision.

Entity resolution is organization-scoped and only uses derived graph data. Low
confidence candidates are not auto-merged; they remain available for review.

Relation states are `unverified`, `verified`, `rejected`, and
`low_confidence`. Low-confidence relations are still stored with evidence and
can be excluded from GraphRAG by downstream filters.

List documents.

Query params:

```text
status=indexed
limit=50
offset=0
sort_by=created_at|updated_at|filename|status
sort_order=asc|desc
```

Response:

```json
{
  "limit": 50,
  "offset": 0,
  "status": "indexed",
  "sort_by": "filename",
  "sort_order": "asc",
  "items": [
    {
      "document_id": "uuid",
      "filename": "policy.pdf",
      "file_type": "pdf",
      "status": "indexed",
      "graph_extraction_status": "completed",
      "page_count": 24,
      "chunk_count": 92,
      "error_message": null,
      "error_details": null,
      "updated_at": "2026-05-07T10:05:00Z",
      "created_at": "2026-05-07T10:00:00Z"
    }
  ],
  "total": 1
}
```

### GET `/documents/{document_id}`

Returns document metadata and current lifecycle state.

Response:

```json
{
  "document_id": "uuid",
  "filename": "policy.pdf",
  "file_type": "pdf",
  "status": "processing",
  "graph_extraction_status": "extracting",
  "language": "en",
  "page_count": 24,
  "chunk_count": 92,
  "checksum": "sha256:...",
  "error_message": null,
  "error_details": null,
  "chunking_diagnostics": {
    "strategy": "adaptive_hybrid",
    "selected_strategy": "page_aware",
    "profile_source": "custom_profile",
    "profile_version": "1.0",
    "chunk_size_tokens": 700,
    "chunk_overlap_tokens": 120,
    "ocr_applied": true,
    "reason_codes": ["pdf_ocr_applied"],
    "token_distribution": {
      "min_tokens": 120,
      "max_tokens": 260,
      "avg_tokens": 188.5,
      "total_tokens": 7917
    }
  },
  "lifecycle_timeline": [
    {
      "step": "extract",
      "label": "Extract",
      "description": "Extract raw text and metadata from source files.",
      "status": "completed",
      "document_id": "uuid",
      "pipeline_run_id": "uuid",
      "pipeline_type": "document.process",
      "started_at": "2026-05-07T10:01:00Z",
      "completed_at": "2026-05-07T10:01:03Z",
      "duration_ms": 3000,
      "logs": ["extracted 24 pages"]
    }
  ],
  "created_at": "2026-05-07T10:00:00Z",
  "updated_at": "2026-05-07T10:04:00Z"
}
```

Notes:

- `chunking_diagnostics` is nullable for documents indexed before diagnostics were recorded.
- The diagnostics payload is safe for UI display: it contains strategy metadata, heuristics, and aggregate counts only.
- `language`, `language_source`, `language_confidence`, `ocr_languages_override`, and `ocr_quality_snapshot` power the multilingual troubleshooting UI and should remain safe for display.

### PATCH `/admin/documents/{document_id}/language`

Override the detected document language for admin troubleshooting.

Request:

```json
{
  "language": "fr"
}
```

Notes:

- Restricted to `owner` and `admin` roles.
- Accepts `en`, `de`, `es`, `fr`, or `null` to clear the override.
- Updates `language_source` to `admin_override`.

### PATCH `/admin/documents/{document_id}/ocr-config`

Override OCR language selection for a document.

Request:

```json
{
  "ocr_languages": ["fr", "en"]
}
```

Notes:

- Restricted to `owner` and `admin` roles.
- Accepts `en`, `de`, `es`, `fr`, or `null` to clear the override.
- Languages are validated before being converted to the internal Tesseract
  code string.

### GET `/documents/{document_id}/status`

Returns a compact status payload for polling-only clients, including the
latest graph extraction state.

Response:

```json
{
  "document_id": "uuid",
  "status": "processing",
  "graph_extraction_status": "extracting",
  "error_message": null,
  "error_details": null,
  "updated_at": "2026-05-07T10:04:00Z"
}
```

### POST `/documents/{document_id}/graph/reindex`

Queue a graph-only re-extraction run for an existing document.

Response status: `202 Accepted`

Response:

```json
{
  "document_id": "uuid",
  "status": "pending",
  "queue_status": "queued"
}
```

Notes:

- Access is restricted to `owner` and `admin` roles.
- Re-run clears the previous graph facts for the document before rebuilding.
- Graph extraction failures are tracked separately from the base document
  lifecycle so non-graph ingestion still remains available if Neo4j is down.

Failed response example:

```json
{
  "document_id": "uuid",
  "status": "failed",
  "error_message": "qdrant upsert failed",
  "error_details": {
    "stage": "index",
    "code": "QDRANT_UPSERT_FAILED",
    "category": "infrastructure",
    "retryable": true,
    "message": "qdrant upsert failed"
  },
  "created_at": "2026-05-07T10:00:00Z",
  "updated_at": "2026-05-07T10:05:10Z"
}
```

### GET `/documents/{document_id}/chunks`

Returns paginated chunk previews.

Query params:

```text
limit=20
offset=0
include_full_text=false
chunk_id=<uuid>   # optional (R07-06)
```

`chunk_id` (optional UUID, R07-06) returns only that chunk when it belongs to this
document and the active `index_version`: `items` holds at most one chunk and `total`
is `1`, or `items` is empty and `total` is `0` when the chunk belongs to another
document. Access checks are unchanged (another organisation's document is still
`404`), and a malformed UUID is `422`. Without `chunk_id` the listing is unchanged.
The document page uses it to show one cited chunk.

### GET `/documents/{document_id}/chunks/{chunk_id}/passage`

One cited passage, ready to be shown (`document:view` on the document; another
organization's document and an unknown chunk are `404`).

Query params: `start` and `end`, the `start_offset` and `end_offset` of the citation. Both
count characters (code points) of the chunk text, `end` exclusive. Without them, or when they
do not fit the chunk, nothing is marked.

```json
{
  "document_id": "uuid",
  "chunk_id": "uuid",
  "filename": "policy.pdf",
  "file_type": "pdf",
  "page_number": 4,
  "page_count": 12,
  "section": "Leave > Annual leave",
  "text": "...the chunk text...",
  "highlight_start": 120,
  "highlight_end": 164,
  "pages": [
    {
      "page_number": 4,
      "image": "data:image/jpeg;base64,...",
      "width": 1190,
      "height": 1600,
      "boxes": [[0.12, 0.31, 0.88, 0.33]]
    }
  ],
  "page_mark": "exact"
}
```

- `pages` is filled for PDF files only: the page of the quote, or two when it runs over a page
  break. Boxes are fractions of the page, origin top left, one per line of the quote.
- `page_mark` is `exact` (the quote itself is marked), `area` (a scan without a text layer: only
  the stored boxes of the chunk are known), or `none`.
- `image` is `null` when the page cannot be drawn; the text is still returned.
- `page_number` and `page_count` are `null` for files without pages (DOCX, TXT, connector
  items); `section` says where the passage is.
- The response is `Cache-Control: private, no-store`.

Lists that page with `limit`, `offset` and `total` (collections, collection documents,
team members, verified answers, and documents sorted by anything but `created_at`) are
enough for a count and "Load more" in the UI; documents sorted by `created_at` use the
keyset `cursor` / `next_cursor` pages with `include_total=true` on the first page.

Response:

```json
{
  "document_id": "uuid",
  "limit": 20,
  "offset": 0,
  "include_full_text": false,
  "items": [
    {
      "chunk_id": "uuid",
      "page_number": 4,
      "chunk_index": 12,
      "created_at": "2026-05-07T10:02:30Z",
      "text_preview": "Employees are entitled to...",
      "text": null,
      "token_count": 690,
      "embedding_model": "text-embedding-3-small",
      "index_version": "v1",
      "section_path": "Policy > Leave",
      "language": "en",
      "chunk_level": 0,
      "child_count": 0,
      "source_start_offset": 820,
      "source_end_offset": 1510
    }
  ],
  "total": 92
}
```

### GET `/documents/{document_id}/citations/{citation_id}/preview`

Returns a permission-filtered citation preview for a specific citation. This
endpoint is intended for rendering citation popovers and source inspectors in
the frontend.

Implementation notes, UI behavior, and regression fixtures are documented in
[docs/24_CITATION_PREVIEW_ARCHITECTURE.md](./24_CITATION_PREVIEW_ARCHITECTURE.md).

Response:

```json
{
  "citation_id": "uuid",
  "document_id": "uuid",
  "chunk_id": "uuid",
  "filename": "policy.pdf",
  "document_title": "policy.pdf",
  "document_type": "pdf",
  "document_owner_email": "owner@example.com",
  "document_version_label": "v3",
  "document_last_updated_at": "2026-05-20T08:30:00Z",
  "document_last_indexed_at": "2026-05-20T08:15:00Z",
  "page_number": 4,
  "chunk_index": 12,
  "section_path": "Policy > Leave",
  "source_section": "Section 4.1",
  "source_provider": "confluence",
  "source_provider_label": "Confluence",
  "source_title": "Leave policy",
  "source_key": "page-123",
  "source_url": "https://confluence.example.test/wiki/spaces/ENG/pages/123",
  "source_link_allowed": true,
  "document_url": "https://app.rudix.test/documents/uuid?chunk_id=uuid&citation=uuid",
  "snippet": "Employees are entitled to ...",
  "highlight_start_offset": 0,
  "highlight_end_offset": 29,
  "source_start_offset": 820,
  "source_end_offset": 1510,
  "source_last_synced_at": "2026-05-07T10:00:00Z",
  "source_content_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "source_sync_version": 5,
  "source_visibility": "org_wide",
  "source_trust_status": "trusted",
  "freshness_state": "current",
  "doc_trust_status": "current",
  "doc_review_status": "current",
  "doc_version_label": "v3",
  "doc_unreviewed_warning": false,
  "doc_deprecated_warning": false,
  "doc_ocr_quality_status": "high",
  "doc_ocr_low_confidence_warning": false,
  "request_id": "req-123"
}
```

Behavior:

- Enforces organization membership, document access, collection permissions,
  and connector ACLs server-side before returning preview data.
- Supports uploaded documents and connector-backed sources.
- Shows source links only when the connector source is available to the current
  user; uploaded documents always fall back to the internal document link.
- Returns `404` with `detail.code = citation_not_found` when the citation does
  not exist, is malformed, or is not visible in the requested document scope.
- Returns `404` with `detail.code = citation_unauthorized` when the source is
  no longer accessible through connector ACLs.
- Returns `409` with `detail.code = citation_not_indexed` when the citation
  points at a document or chunk that is not yet indexed.
- Returns `409` with `detail.code = citation_stale` when the source is stale,
  expired, or otherwise no longer current enough for preview.
- Returns `410` with `detail.code = citation_deleted` when the source document
  or connector-backed item has been deleted or retained under deletion policy.
- Echoes the request identifier in both the response body and the
  `X-Request-ID` response header for troubleshooting.
- Never exposes hidden prompts, raw credentials, or chunks outside the user's
  authorization scope.

### DELETE `/documents/{document_id}`

Soft-delete a document and enqueue deletion of its stored files and Qdrant assets.

Response status: `202 Accepted`

Response:

```json
{
  "document_id": "uuid",
  "status": "deleting"
}
```

If the record is already deleted, the endpoint is idempotent and may return:

```json
{
  "document_id": "uuid",
  "status": "deleted"
}
```

### POST `/documents/{document_id}/reindex`

Queue a re-index run for an existing document.

Optional request body:

```json
{
  "chunking_profile_id": "uuid",
  "force": true
}
```

or

```json
{
  "chunking_profile_config": {
    "strategy": "page_aware",
    "chunk_size_tokens": 700,
    "chunk_overlap_tokens": 120,
    "language": "en",
    "min_tokens": 88,
    "strategy_options": {}
  }
}
```

Response status: `202 Accepted`

Response:

```json
{
  "document_id": "uuid",
  "status": "processing",
  "queue_status": "queued"
}
```

Conflict cases (`409 Conflict`):

- Document is already `processing` unless `force: true` is set.
- Document is `deleting`.
- Document is `deleted`.
- `force: true` only bypasses the `processing` guard for stuck jobs; it does not bypass delete/quarantine/blocked safety checks.

Notes:

- Access is restricted to `owner` and `admin` roles.
- Supply at most one override: `chunking_profile_id` or `chunking_profile_config`.
- Use `force: true` only to recover a document that is stuck in `processing`; normal re-index requests should omit it.
- Enqueue failure returns `503` and restores the previous document status/error fields.
- Re-index worker uses index-version scoped cleanup before upsert to keep retries idempotent:
  - Deletes prior Qdrant points for `{organization_id, document_id, index_version}`.
  - Rebuilds chunks/vectors for the active `index_version`.

## Collections

Public operations (docs/29): `GET /collections`, `POST /collections`,
`GET /collections/{collection_id}`, `PATCH /collections/{collection_id}`,
`DELETE /collections/{collection_id}`, `GET /collections/{collection_id}/documents`,
`POST /collections/{collection_id}/documents`, and
`DELETE /collections/{collection_id}/documents/{document_id}`.

- Search: since `1.0.0` (R10-01) `GET /collections?search=<text>` (at most 120 characters)
  matches collection names, and `GET /documents?search=<text>` (at most 255) matches file
  names, as `search` does on `GET /chat/sessions`. The old names `name_query` and
  `filename_query` keep working as deprecated aliases (`deprecated: true` in OpenAPI): a
  request that uses one answers with `Deprecation: @<unix seconds>` and
  `Link: <docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md#deprecated-parameters>; rel="deprecation"`
  (no `Sunset`: removal only in `/api/v2`) and is counted in
  `rudix_deprecated_parameter_requests_total{route,parameter}`. Sending both names with
  different values answers `422 VALIDATION_ERROR` with one `error.details` item of type
  `conflicting_parameters`; equal values are accepted. The helper is
  `deprecated_query_alias()` in `app/core/deprecation.py`.
- Lists return `items`, `total`, `limit`, `offset` (and `freshness` on `GET /collections`).
- Credentials (1.0.0): API keys and service-account tokens with `collections:read` can list
  and read collections and their documents; `collections:write` adds create, update,
  delete, and membership changes. Writes record the acting user, so service-account tokens
  and API keys whose creator is gone answer `403 CREDENTIAL_NOT_LINKED_TO_USER`. A
  credential without the scope answers `403` (`API key does not have the required scopes`).
  Users keep exactly the earlier checks (`require_permission` on the reads and writes that
  had it, visibility rules on the lists). A key acts for its creator without an organisation
  role, so access policies (`admin_only`, `selected_roles`) apply to it as to a member, and
  another organisation's collection is `404 COLLECTION_NOT_FOUND`
  (`app/auth/credential_scopes.py`, `tests/test_collections_api_key_scopes.py`).
- `DELETE /collections/{collection_id}` archives the collection and answers `200` with
  `{"collection_id", "archived": true}`; removing a document from a collection answers
  `204` without a body (see the contract review below).
- `PATCH /collections/{collection_id}` answered `500` (the response read the
  database-set `updated_at` lazily after the flush) before `1.0.0`; it answers `200` now.

## Chat

### POST `/chat/sessions`

Create a chat session.

Request:

```json
{
  "title": "Policy questions"
}
```

Response:

```json
{
  "session_id": "uuid",
  "title": "Policy questions",
  "message_count": 0,
  "created_at": "2026-05-07T10:00:00Z",
  "updated_at": "2026-05-07T10:00:00Z"
}
```

### GET `/chat/sessions`

List chat sessions for the active principal (organization + user scoped).

Query params:

```text
limit=20
offset=0
```

Response:

```json
{
  "limit": 20,
  "offset": 0,
  "total": 1,
  "items": [
    {
      "session_id": "uuid",
      "title": "Policy questions",
      "message_count": 2,
      "created_at": "2026-05-07T10:00:00Z",
      "updated_at": "2026-05-07T10:01:10Z"
    }
  ]
}
```

### GET `/chat/sessions/{session_id}`

Get a single chat session for the active principal.

Response:

```json
{
  "session_id": "uuid",
  "title": "Policy questions",
  "message_count": 2,
  "created_at": "2026-05-07T10:00:00Z",
  "updated_at": "2026-05-07T10:01:10Z"
}
```

### GET `/chat/sessions/{session_id}/messages`

List the messages of one of the caller's own chat sessions (R04-04 cursors, R05-11 order).

Query parameters:

| Name | Default | Notes |
|---|---|---|
| `order` | `asc` | `asc`: oldest first (conversation order, the behaviour before `0.5.0`). `desc`: newest first, for loading the latest page of a long history first. |
| `limit` | `200` | 1 to 500 |
| `offset` | `0` | Cannot be combined with `cursor` |
| `cursor` | none | `next_cursor` of the previous page in the same `order` |
| `include_total` | `true` without a cursor, `false` with one | |

- The sort key is `(created_at, role rank, id)` with the user turn before the assistant turn
  within one timestamp; `desc` walks the same key backwards, so a full `desc` walk is exactly
  the reversed `asc` walk.
- Items are returned in the order requested. A client that renders oldest at the top reverses
  each `desc` page.
- A cursor is bound to its order: an `asc` cursor sent with `order=desc` (or the reverse) is
  rejected with `400` `Invalid pagination cursor`.
- A session that does not exist, belongs to another user, or belongs to another organisation
  returns `404` `Chat session not found` in both orders.

Response:

```json
{
  "items": [
    {
      "message_id": "uuid",
      "role": "assistant",
      "content": "...",
      "confidence_score": 0.82,
      "confidence_category": "high",
      "citations": [],
      "created_at": "2026-05-07T10:01:10Z"
    }
  ],
  "total": null,
  "limit": 50,
  "offset": 0,
  "next_cursor": "opaque"
}
```

### POST `/chat`

Main real-time RAG query endpoint.

Request:

```json
{
  "question": "What is the leave policy?",
  "chat_session_id": "uuid-optional",
  "document_ids": ["uuid"],
  "top_k": 5,
  "rerank": true,
  "answer_language": "auto"
}
```

Notes:

- `rerank=true` applies provider-backed cross-encoder reranking on retrieved
  candidates before prompt construction when reranking is enabled by the active
  RAG profile.
- Rerank provider, model, timeout, batch size, input limit, and fallback
  behavior are controlled through the active RAG profile or the
  `RERANK_DEFAULT_*` environment settings.
- `rerank=false` skips the rerank pass and returns raw retrieval ordering
  (similarity-only) up to `top_k`.
- If reranking fails, times out, or the provider is unavailable, the backend
  falls back to the original retrieval order and records rerank diagnostics.
- When `FEATURE_ENABLE_GRAPH_RAG=true`, the backend may expand Qdrant hits with
  evidence-backed Neo4j context that is still scoped to the caller organization
  and allowed document IDs. Graph-only facts are not cited unless a matching
  document/chunk reference exists in the retrieved context.
- When `FEATURE_ENABLE_CONFLICT_DETECTION=true` or the active RAG profile sets
  `conflict_detection_enabled=true`, the backend compares retrieved sources
  before generation and returns conflict metadata when evidence disagrees.
- When `FEATURE_ENABLE_LANGUAGE_AWARE_RAG=true`, the backend detects the
  question language, resolves the answer language, and records both values in
  chat debug metadata.
- The chat response payload includes `agreement_level`, `conflict_detected`,
  `conflict_summary`, `conflicting_document_ids`, `preferred_document_ids`, and
  per-citation `conflict_status` metadata so the UI can warn about conflicts and
  compare sources safely.
- `sentence_sources` (additive) says which part of `answer` rests on which citations:
  `[{"start": 0, "end": 42, "citation_numbers": [1, 3]}]`. `start` and `end` count UTF-16 code
  units, as JavaScript strings do (`answer.slice(start, end)`), and `end` is exclusive. In
  languages that count code points, an emoji or another character above U+FFFF counts as two.
  `citation_numbers` count from 1 in the `citations` list of the same response. The ranges are
  sorted and do not overlap. A sentence without support has no range. `[]` means that no
  sentence has a source, `null` that it is not known (messages from before,
  `CHAT_SENTENCE_SOURCES_ENABLED=false`, classic agent modes). The field is in `POST /chat`,
  `generation.final`, `chat.completed`, the message list, shared chats, shared answers, and the
  `outcome` of agent runs. The answer text never holds the markers it comes from (docs/03,
  "Sentence sources").
- Messages of `GET /chat/sessions/{id}/messages` and of shared chats carry `not_found`,
  `citation_validation_failed`, and `verification_failed`; `false` when it was not stored.
  Shared answers carry `not_found`.
- Stable codes stand next to the English texts, which stay for older clients:
  `source_freshness_warning_code` (`sources_not_current`; on a citation of a shared answer
  `source_not_current`), `conflict_summary_code` (`sources_disagree`,
  `sources_partly_disagree`), and `warning_items` (`[{"code", "count"}]`, in the order of
  `warning_reasons`) in `trust_metadata.freshness` (`all_excluded_fallback`, `stale_sources`,
  `unreviewed_sources`, `draft_sources`, `deprecated_sources`, `excluded_sources`) and in
  `trust_metadata.evidence_quality` (`table_low_confidence`, `extraction_quality_low`,
  `processing_incomplete`). A stopped agent run already has `error.code`. Clients translate the
  code and show the English text for a code they do not know. Snapshots from before have no
  items.
- Citations of a document that was restricted from the assistant, quarantined, or deleted after
  the answer are left out of the message list, shared chats, and shared answers.
- Debug telemetry includes conflict-detection latency and the preferred versus
  conflicting document sets for admin-visible diagnostics.
- Prompt builder enforces grounded-only behavior: no outside knowledge, no fake citations, and explicit treatment of retrieved document text as untrusted input.
- Answer language instructions must not rewrite citation text; citations always
  refer back to source chunk text exactly as stored.
- The active `answer_generation` prompt template version is resolved per organization and persisted on assistant chat messages for rollback/evaluation traceability.
- Trust metadata `model.prompt_format` (`lean` or `legacy`) and `model.prompt_format_version` (`2` or `1`) record which built-in answer prompt format was sent (R12-05, `CHAT_LEAN_PROMPT_ENABLED`); both are `null` when no answer prompt was built.
- Prompt context blocks include source metadata (`document_id`, `chunk_id`, `filename`, `page_number`) plus retrieval metadata (`similarity_score`, `original_rank`, `rerank_score`, `rerank_rank`, `final_rank`) and an explicit allowed chunk ID list for citation validation.
- LLM is instructed to return strict JSON (`answer`, `not_found`, `citations`) for deterministic downstream parsing.
- Backend requests JSON mode when supported by the selected model/provider and transparently retries without JSON mode for providers that do not support `response_format`.
- If model output is still not valid structured JSON after retries, backend falls back to a safe not-found response (no citations).
- Model citations are validated against retrieved final context: chunk IDs must exist, filename/page are repaired from authoritative chunk metadata, and the quote is always taken from the chunk text: the passage the model or the answer quotes, else the sentences that share the most words with the answer. `start_offset` and `end_offset` are set only when such a passage was found; otherwise `text_snippet` is the start of the chunk and nothing is marked. `[n]` markers in the answer are renumbered when a citation is dropped or repeated.
- When model citations are missing or invalid, backend cites the retrieved chunks that hold a passage supporting the answer, or all of them when none can be told apart (unless `not_found=true`).
- `page_number` of a citation is the page of the quote, and `null` for files without pages (use `source_section`). `trust_metadata.retrieval.retrieved_document_count` is the number of different documents the search found; the cited files are the distinct `document_id` values of `citations`.
- Citation validation quality contributes to final confidence scoring.
- On success, question/answer/citations and assistant telemetry (`latency_ms`, `model_name`, token counts, `cost_usd`) are persisted transactionally to `chat_messages`/`citations`.
- A `usage_events` row (`event_type=chat.completion`) is recorded transactionally for billing/admin analytics with latency, confidence, and retrieval metadata.
- Trust metadata also stores a safe `query_interpretation` snapshot for advanced diagnostics: intent, retrieval strategy, complexity, optional rewrite preview, and sub-questions. It does not include prompts or chain-of-thought, and org admins can disable the rewrite preview flag.
- LLM stage metrics include latency, token counts, model name, and approximate cost telemetry for orchestration persistence.

Response:

```json
{
  "chat_session_id": "uuid",
  "message_id": "uuid",
  "answer": "Employees receive 20 paid leave days per year.",
  "confidence_score": 0.89,
  "confidence_category": "high",
  "confidence_explanation": {
    "top_similarity": 0.89,
    "average_similarity": 0.84,
    "top_rerank_score": 0.91,
    "citation_support_score": 1.0,
    "citation_validation_score": 1.0,
    "citation_coverage_score": 1.0,
    "retrieval_agreement_score": 0.96,
    "raw_score": 0.89,
    "citation_validation_multiplier": 1.0,
    "not_found_penalty_multiplier": 1.0,
    "no_context": false,
    "not_found_signal": false,
    "weights": {
      "top_similarity": 0.35,
      "average_similarity": 0.2,
      "rerank_score": 0.2,
      "citation_support": 0.15,
      "agreement": 0.1
    },
    "thresholds": {
      "medium": 0.5,
      "high": 0.8
    }
  },
  "not_found": false,
  "citations": [
    {
      "document_id": "uuid",
      "chunk_id": "uuid",
      "filename": "policy.pdf",
      "page_number": 4,
      "score": 0.91,
      "similarity_score": 0.89,
      "original_rank": 3,
      "rerank_score": 0.91,
      "rerank_rank": 1,
      "final_rank": 1,
      "text_snippet": "Employees receive 20 paid leave days...",
      "start_offset": 120,
      "end_offset": 164
    }
  ],
  "query_interpretation": {
    "intent": "policy",
    "intent_label": "Policy",
    "complexity": "simple",
    "retrieval_strategy": "decompose",
    "rewrite_preview_enabled": true,
    "rewritten_query_preview": "leave policy for contractors",
    "sub_queries": [
      "What is the leave policy?",
      "Who qualifies for leave?"
    ]
  },
  "debug": {
    "latencies_ms": {
      "embed": 34,
      "retrieve": 18,
      "rerank": 1,
      "prompt": 0,
      "llm": 620,
      "persist": 5,
      "total": 678
    },
    "retrieval_count": 10,
    "selected_count": 5,
    "rerank_applied": true,
    "rerank_enabled": true,
    "rerank_provider": "openai",
    "rerank_model": null,
    "rerank_fallback_used": false,
    "rerank_fallback_reason": null,
    "rerank_input_count": 10,
    "rerank_batch_count": 2,
    "rerank_prompt_tokens": 1240,
    "rerank_completion_tokens": 48,
    "rerank_total_tokens": 1288,
    "rerank_cost_usd": 0.0,
    "detected_language": "de",
    "answer_language_used": "de",
    "embedding_model": "text-embedding-3-small",
    "llm_model": "gpt-5.4-mini",
    "prompt_template_key": "answer_generation",
    "prompt_template_version": 3,
    "prompt_template_version_id": "uuid",
    "graph_context_enabled": false,
    "graph_context_used": false,
    "graph_context_unavailable": false,
    "graph_context_reason": null,
    "graph_seed_entity_count": 0,
    "graph_related_entity_count": 0,
    "graph_chunk_count": 0,
    "graph_max_hops_used": 0,
    "graph_relation_types_used": []
  },
  "created_at": "2026-05-09T10:01:10Z"
}
```

Not-found behavior:

- When no relevant chunks are retrieved (or confidence is below threshold), response returns `not_found=true`, no citations, and answer:
- `"I could not find this information in the uploaded documents."`

Caches, budgets, and the verified-answer shortcut (0.5.0, R05-04 and R05-05; additive):

- `trust_metadata.stage_degradations` (new, default `[]`): one entry per optional stage the
  latency budget cut short, `{"stage", "reason", "action"}` with `reason` one of
  `deadline`, `budget`, `error` and `action` such as `original_question`, `vector_only`,
  `original_order`, `skipped`, `single_generation`, or `answer_withheld`. Without
  `CHAT_TOTAL_DEADLINE_MS` or a `CHAT_STAGE_BUDGET_*_MS` only `verify` and `conflict` can
  appear, with reason `error`: the helper call failed or its output was cut or invalid. In
  strict grounded verification that withholds the answer too. Required stages
  are never listed; in strict grounded verification an exhausted verify budget returns
  `not_found=true` and `verification_failed=true`, never unverified text.
- `trust_metadata.stage_skips` (0.9.0, R09-09; additive, default `[]`): one
  `{"stage", "reason"}` entry per optional stage the stage gate did not run, `reason` one of
  `plan_excluded` (the organisation's plan excludes it), `flag_off` (the
  organisation-resolved feature flag is off), or `profile_off` (the RAG profile turns it off).
  It records the gate decision, not whether the stage would have applied to the question.
  The usage event of the run also gains `metadata.stage_costs` (per ledger stage:
  `prompt_tokens`, `completion_tokens`, `cost_usd`, `estimated`) and `metadata.plan_key`;
  cancelled runs add `cost_usd` to each `token_ledger` entry and record `plan_key`.
- `trust_metadata.pipeline_depth` (1.2.0, R12-07; additive, default `null`): present when an
  adaptive depth setting (`CHAT_ADAPTIVE_REWRITE_ENABLED`, `CHAT_ADAPTIVE_VERIFIER_ENABLED`,
  `CHAT_ADAPTIVE_CONFLICT_ENABLED`) is on. `question_complexity` (`simple`, `moderate`,
  `complex`), `complexity_signals`, and `decisions`: one `{"stage", "decision", "reason",
  "max_sub_queries", "signals"}` entry per adaptive decision, `stage` one of
  `query_rewriting`, `query_decomposition`, `grounded_verification`, `conflict_detection`,
  `decision` one of `ran`, `skipped`, `capped` (docs/03, "Adaptive pipeline depth"). Names,
  levels, reasons, and counts only.
- `trust_metadata.result_cache` (1.2.0, R12-08; additive, default `null`): present when a
  result cache served the run. `answer_served_from_cache`, `answer_cache_kind` (`exact` or
  `semantic`), `original_generated_at` (when the reused answer was generated; no id of the
  original message, session, or user), `rewrite_cache_hit`, `retrieval_cache_hit`. A cached
  answer keeps the response shape (`answer`, `citations`, `confidence_score`, ...); its usage
  event has zero model tokens and `metadata.cache_hit: true` with `metadata.answer_cache_kind`
  (both absent otherwise). The step stream gains an `answer_cache` activity step on a hit
  (docs/03, "Result caches").
- Follow-up questions (1.2.0, R12-09; `CHAT_HISTORY_MODE`, default `off`): request and
  response shapes are unchanged. With `condense`, a question sent with an existing
  `chat_session_id` may be answered as a standalone rewrite built from the session's earlier
  turns; the stored user message (and `GET /chat/sessions/{id}/messages`) keeps the question
  as asked, and citations come from a fresh retrieval only. The `chat.completion` usage event
  gains `metadata.conversation_history` (`method`, `reason`, `rewritten`,
  `prior_turn_count`, `turns_used`, `summary_used`; absent when the mode is off), and the
  background summary writes `chat.history_summary` usage events (docs/03, "Follow-up
  questions"). Trust metadata is unchanged.
- Verified-answer shortcut (`CHAT_VERIFIED_ANSWER_SHORTCUT_ENABLED`, off by default): when
  on, a published card whose question equals the normalised question and whose citations all
  pass the caller's read, cite, scope, and chunk checks is evaluated, but the response is
  unchanged (shadow mode): the answer is still generated. Returning the card needs a
  contract decision first, because `confidence_score` is a required number and the API does
  not invent one for a verified answer. The additive trust fields `answer_source`
  (`"verified_answer"`) and `verified_answer_id` are Planned (not implemented) and are not
  in the schema.
- Repeated questions reuse the organisation's cached query embedding; the response and
  `debug` fields are the same as on a cache miss, except that the token ledger in the usage
  event records zero embedding tokens for a cached query.

### WebSocket `/chat/ws`

Streaming alternative to `POST /chat`, enabled with `FEATURE_CHAT_WEBSOCKET_ENABLED`. The client
sends `{"command": "chat.start", "payload": <ChatQueryRequest>}` (also `chat.cancel`,
`chat.resume` (see [Resume](#resume)), and `heartbeat.pong`). The server streams events with one
envelope (`stream_sequence` is set on the events of a run, `null` on connection events):

```json
{
  "event": "chat.error",
  "request_id": "req_123",
  "conversation_id": null,
  "message_id": null,
  "sequence": 3,
  "timestamp": "2026-11-26T10:00:00+00:00",
  "payload": {"quota_type": "questions", "retryable": true, "next_reset_at": "2026-11-27T00:00:00+00:00"},
  "safe_error_code": "plan_limit_exceeded",
  "stream_sequence": 3
}
```

Events include `chat.request.received`, `activity.step.update`, `retrieval.started`,
`retrieval.completed`, `generation.started`, `generation.delta`, `generation.replace`,
`generation.final`, `chat.completed`, `chat.cancelled`, `chat.resumed`, and `chat.error` (see
[Chat event protocol](#chat-event-protocol)).

Parity with `POST /chat` (shared code in `backend/app/application/chat/`):

- The WebSocket always runs the same pipeline stages as `POST /chat` (since 0.5.0;
  `CHAT_PIPELINE_V2` was removed in 1.0.0): query rewriting, context packing, the grounded verifier (strict-mode refusals
  apply), tree search, freshness, OCR, table, and extraction-quality signals, and the AI
  response policy checks. The prompt template is resolved by the same rule (grounded
  questions only). `chat.completed` carries the same `ChatQueryResponse` as `POST /chat`.
- The planning, strategy-selection, and tool-orchestration `activity.step.update` events are
  sent once those decisions are made.
- `sequence` is one counter per connection: heartbeat, `chat.cancel`, and run events never
  repeat a number. `conversation_id` is the chat session id (pre-assigned for a new
  conversation), and `message_id` is the pre-assigned assistant message id on every event
  from `generation.started` on.
- No database connection is held while the model generates; a run that fails before
  persistence writes no chat session or message.
- The plan question quota is checked before any work starts. Nothing is persisted on refusal.
- One question is recorded against the quota in the same transaction as the persisted answer.
- Retrieved chunks from documents the user may not `cite` are dropped before the prompt is built.
  Owners and admins bypass this check.
- Scope-inventory answers (for example "which files are in this scope?") list every readable document, but cite only documents the user may `cite`, on both transports.
- The known quota limit described in [Quotas and plan limits](#quotas-and-plan-limits) applies to
  both transports: the check and the increment are separate, so a burst can overshoot a hard limit.

`safe_error_code` values (`ChatWSSafeErrorCode` in `app/domains/chat/schemas/chat_ws.py`):
`already_running`, `chat_persistence_failed`, `chat_session_not_found`, `document_not_found`,
`generation_failed`, `internal_error`, `invalid_message`, `invalid_request`,
`plan_limit_exceeded`, `provider_busy`, `rate_limit_exceeded`, `rate_limiter_unavailable`,
`resume_unavailable`, `retrieval_failed`.

`provider_busy` (R05-06) means the organisation's concurrent LLM call limit
(`LLM_ORG_MAX_CONCURRENT_CALLS`, off by default) stayed reached for `LLM_ORG_SEMAPHORE_WAIT_MS`;
`POST /chat` answers `429` with `detail.code = "provider_busy"`. Retry after a short delay. An
open provider circuit breaker without a fallback provider is reported as `generation_failed`.
`resume_unavailable` (R05-13) answers a `chat.resume` that cannot be served (see
[Resume](#resume)).

`plan_limit_exceeded` is the WebSocket form of the HTTP `403` with
`detail.code = "plan_limit_exceeded"`. Its `payload` carries only `quota_type`, `retryable`, and
`next_reset_at`. Refusals are counted in `rudix_chat_quota_denied_total{transport}`.

#### Handshake authentication

The handshake is authenticated in this order (`backend/app/application/chat/ws_auth.py`):

1. `?ticket=<ticket>`: a single-use ticket from `POST /chat/ws-ticket`. This is what the browser
   uses. An invalid, reused, or expired ticket fails the handshake; it never falls through to
   another mode. The user, the app session, and a current membership in the ticket's organisation
   are reloaded at redemption, and the role comes from that membership. Handshake headers such as
   `X-Organization-Id` are ignored for ticket auth.
2. `Authorization: Bearer <credential>` header: for non-browser clients. Authenticated exactly like
   HTTP (JWTs, `rudix_` API keys, `svc_` service-account tokens), and `X-Organization-Id` is
   honoured. API-key and service-account principals carry no role, so they still fail the role
   check (`4403`), the same as `POST /chat`.

`?token=<access token>` was removed in 1.0.0 (deprecated in 0.2.0, off by default since 0.5.0;
`CHAT_WS_ALLOW_QUERY_TOKEN` no longer exists and a set value only logs a startup warning). A
handshake that carries only `?token=` closes with `4401` and failure `query_token_removed`; the
token is never validated. Browsers use `?ticket=`, other clients the `Authorization` header.

Close codes: `4401` for any authentication failure (`Unauthorized`, or `Missing auth credentials`
when nothing was sent), `4403` for a role that may not chat, `4429` for too many connections per
user, and `4503` when WebSocket chat is disabled. Rejections log `chat.ws.auth.rejected` with the
method and failure reason (never the credential). Attempts are counted in
`rudix_chat_ws_auth_total{method,outcome}`.

Uvicorn logs the handshake path with its query string. A logging filter on the `uvicorn`,
`uvicorn.error`, and `uvicorn.access` loggers replaces `token`, `ticket`, and `access_token`
query values with `***`.

#### Resume

Since 0.5.0 (R05-13, contract 4.2.7 of `docs/roadmap/V0_5_0_IMPLEMENTATION_PLAN.md`) a run
survives a dropped socket and can be followed again from a new connection.

- Every event of a run carries `stream_sequence` (1, 2, … per assistant message, from
  `chat.request.received` to the terminal event). `sequence` stays the connection counter.
- When Redis is configured, every run event is also written to a buffer keyed by the
  organisation, the user, and the assistant message id
  (`rudix:{env}:chat:resume:v1:{org}:{user}:{message_id}`), kept for
  `CHAT_RESUME_BUFFER_TTL_SECONDS` (default 300) after the last event. Past
  `CHAT_RESUME_BUFFER_MAX_EVENTS` (default 2000) entries, consecutive deltas are merged into
  one entry; a replay still sends only the text after the client's last sequence.
- When the socket drops mid-run, the run keeps going for `CHAT_WS_RESUME_GRACE_SECONDS`
  (default 30; `0` cancels on drop as before 0.5.0), and as long as a resumed connection is
  following it. Then it is cancelled and its partial usage is recorded
  (`chat.completion.cancelled`), as for `chat.cancel`. `chat.cancel` always cancels at once.
  Without Redis there is no buffer and the grace window behaves as `0`. SSE is unchanged: a
  disconnect cancels.

To resume, open a new connection (with a fresh ticket) and send:

```json
{"command": "chat.resume", "payload": {"message_id": "<uuid>", "last_stream_sequence": 12}}
```

`message_id` is the `message_id` of the run's events (set from `generation.started` on);
`last_stream_sequence` is the highest `stream_sequence` the client applied (`0` for none).

1. While the buffer exists, the server sends `chat.resumed` (`{"message_id", "replayed"}`, the
   number of buffered events it replays), the buffered events with a higher
   `stream_sequence` in order, then the live events until `chat.completed`, `chat.error`, or
   `chat.cancelled`. Replayed events keep their `stream_sequence` and `request_id` and get new
   `sequence` numbers on this connection.
2. When the run finished and the buffer expired, it sends `chat.resumed` with `replayed: 0` and
   one `chat.completed` rebuilt from the stored message: `payload.rebuilt = true` and
   `payload.response` with `chat_session_id`, `message_id`, `answer`, `confidence_score`,
   `confidence_category`, `citations`, `trust_metadata`, and `created_at` (no `debug` or
   `confidence_explanation`; read the trust metadata route for details).
3. Otherwise it sends `chat.error` with `resume_unavailable`: the message is unknown, belongs
   to another user or organisation, was cancelled before it was stored, Redis is missing or
   failing, or the buffer expired while it was being followed.

The client discards events whose `(message_id, stream_sequence)` it already applied. The
buffer key contains the organisation and user of the principal, so only the user who started
the run, in the same organisation, can read it. `chat.resume` while another command runs on
the connection answers `already_running`; an invalid payload answers `invalid_request`.
`chat.cancel` while following a resumed run asks that run to cancel too. Outcomes are counted
in `rudix_chat_ws_resume_total{outcome}` and drops in `rudix_chat_ws_drop_total{outcome}`.

### POST `/chat/ws-ticket`

Issues a single-use handshake ticket for `/chat/ws`. Same roles as `POST /chat` (owner, admin,
member, viewer; API keys get `403`) and the same `chat` rate-limit scope. No request body.

Response `200` (with `Cache-Control: no-store`):

```json
{
  "ticket": "opaque-url-safe-string",
  "expires_in": 30
}
```

- The ticket works once and expires after `CHAT_WS_TICKET_TTL_SECONDS` (default 30, range 5-300).
- It is bound to the user, the active organisation (from `X-Organization-Id`, as for any HTTP
  request), and the app session. Revoking the session or removing the membership before use makes
  it fail.
- Only `sha256(ticket)` is stored in Redis (`rudix:ws_ticket:v1:<hash>`); the raw ticket is never
  stored or logged.

Errors:

- `503` with `detail.code = "ws_ticket_unavailable"` when Redis is missing or failing.
- `503` with `detail.code = "chat_websocket_disabled"` when `FEATURE_CHAT_WEBSOCKET_ENABLED=false`.
- `401`, `403`, and `429` as for any protected chat route.

### Chat event protocol

`/chat/ws` and `POST /chat/query/stream` send the same events in the same envelope (shown under
WebSocket `/chat/ws`). Since 0.5.0 (R05-03) the answer text streams as the model writes it.

Per answer (contract 4.2.6 of `docs/roadmap/V0_5_0_IMPLEMENTATION_PLAN.md`):

1. `generation.started` with `payload.mode = "live" | "buffered"`.
2. Any number of `generation.delta` (`{"text": <increment>}`).
3. Optional `generation.replace` (`{"text": <full text>, "reason": "verification" | "policy" |
   "retry" | "fallback" | "normalisation"}`).
4. `citation.validation.*`.
5. `generation.final` (`{"answer", "not_found", "citations", "confidence_score",
   "confidence_category", "citation_validation_failed", "sentence_sources"}`).
6. The existing `chat.completed` after persistence.

Text before `generation.final` is provisional. On `generation.replace` the client replaces all
streamed text; `chat.completed` stays the source of truth. `message_id` (the pre-assigned
assistant message id) is set on every event from `generation.started` on.

Client rules:

- Append each `generation.delta` text to the provisional answer. Render it as provisional (for
  example without citation markers or confidence); deltas never carry citations, and the source
  markers of the model are taken out before a delta is sent.
- On `generation.replace`, discard everything streamed so far and show `payload.text` (it may be
  `""`). Later deltas append to that text.
- On `generation.final`, show `payload.answer` with its citations and confidence. It is the
  validated answer; nothing after it changes the text.
- On `chat.completed`, store `payload.response` (the `ChatQueryResponse` of `POST /chat`, with
  the persisted citation ids). Clients that only read `chat.completed`, or that treat one delta
  as the whole answer and then wait for `chat.completed`, keep working.
- `chat.error` can follow any event; provisional text must then be dropped.

When each event is sent:

- `live` mode: the decoded text of the model's JSON `answer` field streams as it arrives. Output
  that is not a JSON object streams nothing and is sent with `generation.replace`.
- `buffered` mode (strict grounded verification, an AI response policy with a post-generation
  rule that can refuse the answer - `citation_mode = "required"`, `min_sources_required`,
  `min_confidence_threshold`, `no_answer_behavior = "refuse"`, `stale_source_behavior =
  "refuse"` - tree search, or `CHAT_STREAM_MODE=buffered`): no delta is sent until citations
  are validated; the verified text then goes out as `generation.delta`, followed by
  `generation.final`. Text the policy or verifier would withhold is never streamed.
- A provider retry or fallback after text was streamed sends `generation.replace` with
  `{"text": "", "reason": "retry" | "fallback"}` before the new attempt's deltas.
- After verification, when the final text differs from the streamed text, one
  `generation.replace` carries the final text with the last reason that changed it: `policy`
  (post-generation block or disclaimer), `verification` (grounded verifier or refiner), or
  `normalisation` (whitespace trimming, length cap, not-found mapping). This replace comes
  after the `citation.validation.*` events and before `generation.final`.
- Guidance answers stream like grounded answers (`live` unless a blocking policy or
  `CHAT_STREAM_MODE=buffered`); scope-inventory answers send one delta. A blocked question
  (injection guard, policy topic) or a question with no evidence sends no `generation.started`
  and no delta, only `generation.final` and `chat.completed`.
- Cancelling (`chat.cancel` on the WebSocket, a client disconnect on SSE) closes the provider
  stream. No message is stored and no question is counted against the quota; the tokens spent
  are recorded as a `usage_events` row with `event_type = "chat.completion.cancelled"`
  (provider-reported usage, or chars / 4 estimates with `metadata.usage_estimated = true`).

### POST `/chat/query/stream`

Server-Sent Events form of `POST /chat` for clients that cannot use WebSockets. Same request
body (`ChatQueryRequest`), roles (owner, admin, member, viewer), `chat` rate-limit scope, quota,
and pipeline.

- Authorisation, the injection guard, and configuration (pipeline stages 1-3) finish before the
  response starts, so their refusals return the same status and `detail` as `POST /chat`
  (`403` with `detail.code = "plan_limit_exceeded"`, `404` for an unknown document or chat
  session, `401`, `429`). Any later failure is sent as a `chat.error` event with the WebSocket
  `safe_error_code` values, and the stream ends.
- Response `200` with `Content-Type: text/event-stream`, `Cache-Control: no-store`, and
  `X-Accel-Buffering: no`. GZip never compresses this media type.
- Frames (one per event; `data` is the event envelope JSON on one line, and `id` equals its
  `sequence`):

```text
id: 12
event: generation.delta
data: {"event":"generation.delta","request_id":"…","conversation_id":"…","message_id":"…","sequence":12,"timestamp":"…","payload":{"text":"Employees receive"},"safe_error_code":null}

```

- The first event is `chat.request.received` and the last is `chat.completed` or `chat.error`.
  A `: keep-alive` comment is sent when no event was sent for
  `WS_CHAT_HEARTBEAT_INTERVAL_SECONDS`.
- A client disconnect cancels the run at once (partial usage as above). There is no resume for
  SSE; reconnecting starts a new question.
- Usage rows of SSE answers carry `metadata.transport = "sse"`.

### POST `/chat/sessions/{session_id}/messages`

Deprecated (returns 501; kept until its Sunset 2027-03-01, removal 1.1.0)

Legacy ask-a-question contract. Use `POST /chat` instead; the shapes below are kept for reference only.

Request:

```json
{
  "message": "What is the leave policy?",
  "document_ids": ["uuid"],
  "answer_language": "auto",
  "stream": false
}
```

Response:

```json
{
  "session_id": "uuid",
  "message_id": "uuid",
  "role": "assistant",
  "answer": "Employees receive 20 paid leave days per year.",
  "citations": [
    {
      "document_id": "uuid",
      "chunk_id": "uuid",
      "page_number": 4,
      "score": 0.89
    }
  ],
  "created_at": "2026-05-07T10:01:10Z"
}
```

Current behavior:

- Endpoint validates authz and document access, then returns `501`. It is marked `deprecated` in OpenAPI and is removed in the first release after its Sunset (2027-03-01), planned as `1.1.0`.

## Prompt templates

Prompt templates are organization-scoped product configuration for answer generation, summarization, comparison, citation validation, and agent planning.

Auth and safety:

- All prompt-template endpoints require `owner|admin`.
- Every query and mutation is scoped to the active organization.
- Published versions are immutable; edits require a new draft.
- Rollback creates a new published version copied from the selected published source version.
- Audit events record safe metadata only: template key, version numbers, state transitions, and request IDs. Raw prompt content is not written to audit logs.

### GET `/prompt-templates`

List prompt templates for the active organization. Default system templates are lazily created on first access.

Query params:

```text
limit=50
offset=0
```

Response:

```json
{
  "items": [
    {
      "prompt_template_id": "uuid",
      "organization_id": "uuid",
      "template_key": "answer_generation",
      "name": "Answer Generation",
      "description": "Builds grounded answers from retrieved document chunks.",
      "category": "rag",
      "latest_version_number": 3,
      "active_version_number": 3,
      "active_version_id": "uuid",
      "active_state": "published",
      "active_published_at": "2026-06-05T10:00:00Z",
      "eval_run_count": 4,
      "created_at": "2026-06-01T10:00:00Z",
      "updated_at": "2026-06-05T10:00:00Z"
    }
  ],
  "total": 5,
  "limit": 50,
  "offset": 0
}
```

### GET `/prompt-templates/{template_key}`

Return template metadata, active version, version history, and recent eval results for the active version.

`template_key` values:

```text
answer_generation
summarization
comparison
citation_validation
agent_planning
```

### POST `/prompt-templates/{template_key}/drafts`

Create a draft copied from the active version or a supplied source version.

Request:

```json
{
  "source_version_number": 2,
  "change_note": "Adjust citation instructions"
}
```

### PATCH `/prompt-templates/{template_key}/versions/{version_number}`

Update a draft or review version. Published versions return `409`.

Request:

```json
{
  "content": "Answer using only {{ context }} for {{ question }}.",
  "variables": [
    { "name": "context", "required": true },
    { "name": "question", "required": true }
  ],
  "variable_schema": {
    "type": "object",
    "required": ["context", "question"],
    "properties": {
      "context": { "type": "string" },
      "question": { "type": "string" }
    }
  },
  "preview_context": {
    "context": "Policy excerpt...",
    "question": "What changed?"
  },
  "change_note": "Tighten grounding"
}
```

Validation checks:

- Template placeholders must use declared variables.
- Required variables must be present in `preview_context`.
- `variable_schema` must be JSON-schema-like object metadata.
- Safe error messages identify validation categories without returning private document text.

### POST `/prompt-templates/{template_key}/versions/{version_number}/submit-review`

Move a mutable version from `draft` to `review`.

### POST `/prompt-templates/{template_key}/versions/{version_number}/publish`

Publish a mutable version and make it active for the organization.

Request:

```json
{
  "change_note": "Approved after regression eval"
}
```

### POST `/prompt-templates/{template_key}/rollback`

Restore a previous published version by creating a new active published version.

Request:

```json
{
  "version_number": 1,
  "change_note": "Rollback after eval regression"
}
```

### POST `/prompt-templates/{template_key}/preview`

Render a prompt using a version or supplied draft content plus fake context.

Request:

```json
{
  "version_number": 3,
  "context": {
    "question": "What is the leave policy?",
    "context": "Policy excerpt..."
  }
}
```

Response:

```json
{
  "template_key": "answer_generation",
  "version_number": 3,
  "rendered_prompt": "You are a document-grounded assistant...",
  "context": {
    "question": "What is the leave policy?"
  }
}
```

### GET `/prompt-templates/{template_key}/versions/{version_number}/eval-results`

List evaluation runs that recorded the selected prompt template version.

## Collaboration bots

Slack and Microsoft Teams bot access is exposed as a transport adapter around the
same Rudix chat query path used by `/chat`.

Configuration:

- `FEATURE_ENABLE_COLLABORATION_BOTS` controls the whole bot surface.
- `BOT_SLACK_SIGNING_SECRET` verifies Slack signed requests when configured.
- `BOT_SLACK_CLIENT_ID`, `BOT_SLACK_CLIENT_SECRET`, and optional
  `BOT_SLACK_OAUTH_REDIRECT_URI` enable Slack OAuth installation.
- `BOT_SLACK_OAUTH_SCOPES` controls requested Slack app scopes.
- `BOT_TEAMS_SHARED_SECRET` verifies Teams webhook requests using a bearer secret
  when configured.
- `BOT_PROCESS_EVENTS_ASYNC` controls whether public bot events acknowledge
  quickly and deliver the final answer back to the platform.
- `BOT_DELIVERY_TIMEOUT_SECONDS` caps Slack/Teams outbound delivery calls.
- `RATE_LIMIT_BOT_REQUESTS` applies per workspace/team and external user within
  the shared `RATE_LIMIT_WINDOW_SECONDS`.

Admin setup endpoints require `owner|admin`:

- `POST /admin/bots/slack/oauth/start` (optional `scopes`; `redirect_uri` is accepted only
  when it equals the configured callback URL, otherwise `400`)
- `GET /admin/bots/installations`
- `POST /admin/bots/installations`
- `PATCH /admin/bots/installations/{installation_id}`
- `PUT /admin/bots/installations/{installation_id}/credential`
- `DELETE /admin/bots/installations/{installation_id}/credential`
- `GET /admin/bots/installations/{installation_id}/mappings`
- `PUT /admin/bots/installations/{installation_id}/mappings`

Installation records store provider metadata only: provider, external
workspace/team/tenant IDs, enabled/disabled status, display name, optional
default `source_scope`, safe config metadata, and encrypted credential metadata.
Raw Slack or Teams bot tokens are encrypted at rest and never returned by API
responses.

External-user mappings bind one Slack/Teams user ID to a Rudix user in the same
organization. Bot ask events are rejected unless:

- the workspace/team installation exists
- the installation is enabled
- the external user is mapped and active
- the mapped Rudix user is active in the organization
- the request is within the bot rate limit

Provider event endpoints:

- `POST /bots/slack/events`
- `GET /bots/slack/oauth/callback`
- `POST /bots/teams/events`

Slack adapters accept URL verification payloads, JSON event callbacks, and
slash-command form payloads. Teams adapters accept Activity-style JSON payloads.
Both normalize to the same internal ask event:

```json
{
  "workspace_id": "T123 or tenant-id",
  "user_id": "U123 or aadObjectId",
  "text": "What is the leave policy?",
  "source_scope": {
    "mode": "collections",
    "collection_ids": ["uuid"]
  }
}
```

If the event omits `source_scope`, the installation default is used. If neither
is set, the query falls back to normal workspace scope. Collection, source, and
document filters are resolved by the existing source-scope and document-access
services before retrieval.

Slash commands and message text can include lightweight selectors:

- `--collection <collection_id>` limits retrieval to one or more collections.
- `--document <document_id>` forwards explicit document IDs to the same chat
  permission checks used by the web API.

By default, event endpoints return a fast acknowledgement and deliver the final
answer asynchronously to Slack `response_url`, Slack `chat.postMessage` thread,
or Teams Bot Framework conversation endpoints when delivery credentials are
configured. Local/debug callers can set `X-Rudix-Bot-Sync: true` to receive the
full `BotAskResponse` in the HTTP response.

Responses include safe platform-ready text, an optional loading string, the
persisted chat session/message IDs, not-found status, and Rudix citation links:

```json
{
  "ok": true,
  "provider": "slack",
  "response_type": "in_channel",
  "text": "Employees receive 20 paid leave days per year.\n\nSources:\n[1] policy.pdf, p. 4: http://localhost:3000/documents/...",
  "loading_text": "Rudix is searching the permitted sources for an answer.",
  "thread_id": "1710000000.0001",
  "chat_session_id": "uuid",
  "message_id": "uuid",
  "not_found": false,
  "citations": [
    {
      "label": "policy.pdf, p. 4",
      "document_id": "uuid",
      "chunk_id": "uuid",
      "filename": "policy.pdf",
      "page_number": 4,
      "url": "http://localhost:3000/documents/{document_id}?chunk_id={chunk_id}&citation=1"
    }
  ]
}
```

Error responses are safe and actionable:

```json
{
  "ok": false,
  "provider": "teams",
  "response_type": "ephemeral",
  "text": "Your Slack or Teams account is not mapped to a Rudix user.",
  "error": {
    "code": "bot_user_not_mapped",
    "message": "Your Slack or Teams account is not mapped to a Rudix user."
  }
}
```

Audit events:

- `bots.installation.created`
- `bots.installation.updated`
- `bots.credential.updated`
- `bots.credential.cleared`
- `bots.slack.oauth.started`
- `bots.user_mapping.upserted`
- `bots.ask.requested`
- `bots.ask.completed`
- `bots.ask.rejected_disabled`
- `bots.ask.rejected_unmapped_user`
- `bots.ask.rejected_inactive_user`
- `bots.ask.rejected_rate_limited`
- `bots.ask.failed`
- `bots.delivery.completed`
- `bots.delivery.failed`

Audit metadata includes provider, workspace/team/tenant IDs, external user ID,
channel/thread IDs, source-scope mode, chat session/message IDs when available,
citation count, not-found status, and safe outcome data. Raw questions, answers,
tokens, secrets, and private document text are not written to bot audit metadata.

Transport note: official Slack and Microsoft Teams SDKs should remain transport
adapters only. They may acknowledge events quickly and dispatch the normalized
ask event to the same backend service; Rudix authorization, scope resolution,
retrieval, citation rendering, audit, and rate limiting must remain in the core
backend.

### Channel scopes, usage, and disconnect (0.9.0, R09-04)

Owner/admin only, organisation-scoped, under `/admin/bots/installations/{id}`:

- `GET /channel-scopes` and `PUT /channel-scopes` read and replace the typed part of
  `config_json`: `channel_scopes` (at most 500, unique `channel_id`; each with
  `channel_id`, `collection_ids` (at most 50), `document_ids` (at most 200), optional
  `label`, and at least one collection or document), `allowed_scope_modes` (a non-empty
  subset of `all`, `collection`, `documents`, `none`; default all four), and
  `require_channel_mapping` (default `false`). Free-form config keys are kept. A collection
  or document outside the installation's organisation answers `422` with code
  `unknown_collection` or `unknown_document` and the offending ids. The same typed keys
  sent through `POST`/`PATCH /admin/bots/installations` are validated the same way, and a
  generic config write that omits them keeps the stored ones, and so does a Slack OAuth
  reinstall of the same workspace (for example after a disconnect). Audit:
  `bots.channel_scopes.updated`.
- `GET /usage?days=30` (1 to 90) returns per-day counts by outcome from the `bots.ask.*`
  audit rows of that installation (`requested`, `completed`, `failed`, `rejected_*`),
  totals, `total_requests`, `distinct_users` (mapped Rudix users), and `last_activity_at`.
- `POST /disconnect` disables the installation and clears its stored credential in one
  call. Audit: `bots.installation.disconnected`.

Scope resolution for an ask: when the event's channel has a mapping, the mapping is the
scope; a scope the user supplies (`--collection`, `--document`, `source_scope`) must be a
subset of it (a document is allowed when it is listed or belongs to an allowed
collection), otherwise the bot answers error code `scope_not_allowed`. Without a mapping
and with `require_channel_mapping`, the answer is `channel_not_mapped`. Otherwise the
default scope applies as before. The resulting mode (`collection`, `documents`, or `all`)
must be in `allowed_scope_modes`, otherwise `scope_mode_not_allowed`. A user may name at
most 50 documents in one ask (`too_many_documents`, the chat request cap); only a channel
mapping may list more. Mapped documents that were deleted after the mapping was saved are
dropped; when a mapping has no collections and none of its documents remain, the bot
answers `channel_sources_unavailable` instead of searching everything. Rejections are
audited as `bots.ask.rejected_scope` with the code and counted in `rudix_bot_asks_total`
(outcome label = the action suffix). The mapped Rudix user's own permissions still apply
in the chat pipeline, so a mapping never widens access. The defaults keep the 0.8.0
behaviour.

## Email administration

Owner/admin only unless noted; all organisation-scoped. Secret values are never returned.

- `GET /admin/email/status` returns `enabled`, `provider`, `from_address`, `from_name`,
  `reply_to_set`, `provider_configured` (whether the selected provider has its connection
  settings), `test_send_restricted_to_self`, and `deliveries_24h` (`sent`, `failed`,
  `queued`).
- `GET /admin/email/templates` lists the templates admins may preview or test-send
  (allowlisted; the `base.html` layout is excluded). `POST /admin/email/preview` and
  `POST /admin/email/test-send` refuse any other name with `422` `unknown_template`; a
  render failure answers `422` `template_render_failed` without internal detail. Both fill the
  template with sample data (`context` replaces single values) and take `language` (`en`, `de`,
  `es`, `fr`, `ar`, `fa`; default `en`; account emails only). The preview also returns
  `subject` and `text`. A test of an account email is logged under the event of its template.
- `POST /admin/email/test-send` is rate limited per user (the `admin` scope,
  `RATE_LIMIT_ADMIN_REQUESTS` per `RATE_LIMIT_WINDOW_SECONDS`, `429` with `Retry-After`).
  In production it sends only to the caller's own address (`403`
  `test_send_recipient_restricted` otherwise); outside production any recipient is
  allowed, as before.
- `GET /admin/email/delivery-logs` has a typed response (`items`, `total`, `limit`,
  `offset`; each item `id`, `event_type`, `recipient_email`, `subject`, `provider`,
  `status`, `attempt_count`, `provider_message_id`, `created_at`) and filters `status`,
  `event_type`, `recipient` (exact match, case-insensitive), `from`, `to` (ISO
  timestamps), `limit` (larger values are clamped to 200) and `offset`.
- `GET /admin/email/preferences/me` and `PUT /admin/email/preferences/me` stay open to
  every role. Each item now carries `mandatory`; mandatory types (invitations, security
  alerts, and every account email except `invitation_accepted` and `account_welcome`) always
  read as enabled and cannot be turned off. All emails: `backend/README.md`, "Emails".

## Search/debug endpoints

### POST `/retrieval/search`

For admin/debug only.

Request:

```json
{
  "query": "leave policy",
  "document_ids": ["uuid"],
  "top_k": 10
}
```

Response:

```json
{
  "results": [
    {
      "chunk_id": "uuid",
      "filename": "policy.pdf",
      "page_number": 4,
      "text": "...",
      "similarity_score": 0.91
    }
  ]
}
```

## Evaluation

### Machine access for the CI quality gate

Five routes also accept service-account (`svc_`) and API-key (`rudix_`) tokens, checked by
scope instead of role. Logged-in users keep the role checks listed for each route.

| Route                                     | Users                         | Tokens need                                 |
| ----------------------------------------- | ----------------------------- | ------------------------------------------- |
| `POST /evaluations/run`                   | owner, admin                  | `evaluations:run`                           |
| `GET /evaluations/runs`                   | owner, admin, member, viewer  | `evaluations:run` or `quality_gates:run`    |
| `GET /evaluations/runs/{id}`              | owner, admin, member, viewer  | `evaluations:run` or `quality_gates:run`    |
| `POST /quality-gates/{id}/runs`           | owner, admin                  | `quality_gates:run`                         |
| `GET /quality-gates/runs/{id}/report`     | owner, admin, member, viewer  | `quality_gates:run`                         |

Run summaries: `GET /evaluations/runs` omits `summary.metric_report` (1.8.0, R18-05; the report
holds breakdowns and can be large); `GET /evaluations/runs/{id}` returns it. Metric definitions
(P@k over k, MRR@k, nDCG, intervals) are in `docs/12_EVALUATION_AND_MONITORING.md`.

A token missing the scope gets `403` (`Token does not have the required scopes`). Every other
quality-gate route, including override, stays human-only. A gate run triggered by a service
account stores `triggered_by_id = null`; the audit entry carries `actor_type`,
`service_account_id` and `credential_id` instead. An evaluation run started by a service
account (or by an API key whose creator no longer exists) is recorded the same way: its
`evaluation.run.requested` and `evaluation.run.queued` audit entries have `user_id = null`
and the actor fields, and the worker task gets `user_id = null`. Every lookup stays scoped to
the token's own organisation, so another organisation's set or run answers `404`.

With `config.pipeline = "chat"` (1.2.0, R12-11) such a run asks its questions as a
synthetic `admin` principal of the token's organisation (no user), and a user's run asks as
that user, who must still be an `owner` or `admin` member when the worker starts.

### Evaluation runs (1.8.0, R18-09)

All additive. Any role may view; run actions need owner or admin (or an `evaluations:run`
token); review, calibration and pinning need an owner or admin user. Another organization's
id is `404`.

| Route | Request | Response |
| --- | --- | --- |
| `POST /evaluations/run` | config gains `trials`, `executor`, `dataset_version`, `split`, `max_cost_usd`, `allow_draft`; `dry_run`; header `Idempotency-Key` | `202` run with `replayed`; `200` estimate for a dry run |
| `GET /evaluations/runs/{id}/items` | `status`, `target`, `tag`, `changed`, `reference_run_id`, `cursor`, `limit` (max 100) | `items`, `next_cursor` |
| `POST /evaluations/runs/{id}/cancel` | none | `200` run action |
| `POST /evaluations/runs/{id}/retry` | none | `202` run action |
| `POST /evaluations/runs/{id}/rerun` | none | `202` run action |
| `GET /evaluations/runs/{id}/export` | `format=csv\|json` | streamed file |
| `POST /evaluations/runs/{id}/items/{item_id}/review` | `metric`, `score`, `reason` | the stored review |
| `GET /evaluations/runs/{id}/comparison` | `reference_run_id` | comparison report |
| `GET /evaluations/runs/{id}/comparison/items` | `reference_run_id`, `change`, `after`, `limit` | changed questions |
| `GET`, `PUT /evaluation-sets/{id}/reference-run` | `run_id` (or null) | `reference_run_id` |
| `GET /evaluations/calibration` | none | agreement and `verified` |
| `GET`, `POST`, `DELETE /evaluations/calibration/examples` | `after_id`, `limit` | examples |
| `POST /evaluations/calibration/run` | none | `202` |
| `GET /evaluations/schedules`, `/{id}` | `after_id`, `limit` | schedules |
| `POST`, `PATCH`, `DELETE /evaluations/schedules` | `evaluation_set_id`, `name`, `cron`, `timezone`, `enabled`, `config` | schedule; needs the flag `evaluation_schedules` (disable and delete always work) |

Answers, snippets and judge rationales are returned only for documents the caller can open
now; otherwise the row has `answer_restricted: true`. Errors use `detail.code`:
`idempotency_key_reused`, `requires_run_engine_v2`, `executor_not_allowed`,
`cancel_not_supported`, `retry_not_supported`, `run_not_finished`, `nothing_to_retry`,
`cost_limit_unpriced_model` (`max_cost_usd` with a model that has no price and no
`EVALUATION_MAX_RUN_TOKENS`; `rerun` checks it again). A dry run estimate has `unpriced`; the
costs are then `null`.

`retry` queues the errored items and the items a cancel, budget or error-rate stop skipped.
Comparisons match each target with the same target of the reference (chunking configuration,
then label) and answer `409` when there is none. `comparison`, `comparison/items` and
`items?changed=` use their own read limit
(`RATE_LIMIT_EVALUATION_READ_REQUESTS`, default 60 per window). `comparison/items` also takes
`change=regressed|fixed`. The run detail has `progress.items_retryable`, the items `retry`
would queue. Agent task answers are restricted for callers
without the document bypass. A quality gate's metric deltas carry `paired_p_value` and
`paired_ci` as information when the two runs can be paired.

The web pages for these routes are `/evaluations/runs`, `/evaluations/runs/{id}`,
`/evaluations/runs/{id}/compare`, `/evaluations/calibration` and `/evaluations/schedules`.
Comparison metric blocks have `insufficient_data` and, for judged metrics of different judges,
`not_comparable_reason: judge_differs`.
Progress is pushed as the realtime event `evaluation.run` (ids and counts).

### Machine access for the CI evaluation bootstrap

The opt-in `evaluations:manage` scope opens these routes to tokens, for
`ci/scripts/eval_bootstrap.py` (which keeps the CI-managed set and gate in step with
`ci/eval/`). Users keep the role checks listed; the response shapes are unchanged.

| Route                                             | Users                        | Tokens need          |
| ------------------------------------------------- | ---------------------------- | -------------------- |
| `GET /evaluation-sets`                            | owner, admin, member, viewer | `evaluations:manage` |
| `POST /evaluation-sets`                           | owner, admin, member         | `evaluations:manage` |
| `PATCH /evaluation-sets/{id}`                     | owner, admin, member         | `evaluations:manage` |
| `POST /evaluation-sets/{id}/publish`              | owner, admin                 | `evaluations:manage` |
| `GET /evaluation-sets/{id}/questions`             | owner, admin, member, viewer | `evaluations:manage` |
| `POST /evaluation-sets/{id}/questions`            | owner, admin, member         | `evaluations:manage` |
| `PATCH /evaluation-sets/{id}/questions/{qid}`     | owner, admin, member         | `evaluations:manage` |
| `DELETE /evaluation-sets/{id}/questions/{qid}`    | owner, admin, member         | `evaluations:manage` |
| `GET /quality-gates`                              | owner, admin, member, viewer | `evaluations:manage` |
| `GET /quality-gates/{id}`                         | owner, admin, member, viewer | `evaluations:manage` |
| `POST /quality-gates`                             | owner, admin                 | `evaluations:manage` |

The scope grants only the `evaluations:manage` permission, and no other scope grants it.
Only a creator holding `evaluations:manage` (owner, admin, or a custom role with it) can put
the scope on an API key or service account (`POST /admin/api-keys`, `POST
/admin/service-accounts`); anyone else gets `403` (`You cannot grant a scope with permissions
you do not hold`).
Deleting, duplicating or importing into a set, its versions, and updating, deleting or
overriding a gate stay human-only. Every lookup is scoped to the token's organisation:
another organisation's set, question or gate answers `404` and is never listed. Writes by a
service account store `null` in `owner_id`, `published_by_id`, `created_by_id` and the audit
`user_id`, and the audit metadata carries `actor_type`, `service_account_id` and
`credential_id`; a user-linked API key records its creator.

Quality gate thresholds (`POST`/`PATCH /quality-gates`, `thresholds`) accept, in 1.2.0,
`tokens_per_question_max`, `llm_calls_per_question_max` (both `>= 0`), and
`paired_accuracy_tolerance` (`0..1`, needs `baseline_evaluation_run_id`); failed checks are
named `tokens_per_question_max`, `llm_calls_per_question_max`, and `paired:<metric>`.
Legacy runs report `tokens_per_question` from the generation call only and no call count,
so token budgets are meant for runs with `pipeline: "chat"`.

Agent evaluation (1.3.0, R13-08), all additive:

- `PATCH /evaluation-sets/{id}` accepts `scope.dataset_type` `rag` (default) or `agent_task`;
  any other value is a `422`. An `agent_task` set's runs go through the agent loop (the
  run's `pipeline` does not apply) and must be started by a user (`owner` or `admin`): a
  service-account run fails in the worker before any task runs. While agentic mode is off
  (`FEATURE_ENABLE_AGENTS=false`) an agent-task run also fails in the worker before any
  task runs, and no agent run is created: the kill switch holds as on `POST /agent/runs`.
- `POST`/`PATCH .../questions` validate `metadata.agent_task` (`expected_tools`,
  `expected_tool_order` `set`|`sequence`, `required_facts`, `required_citations`
  `[{document_id, chunk_id?}]`, `forbidden_tools`, `max_steps`, `max_tokens`,
  `expect_not_found`, `document_ids`); an invalid spec is a `422` whose message names the
  field location only (the standard validation payload still carries the caller's own
  rejected `input`). The normalized spec is stored and returned in `metadata`.
- Run summaries of agent-task runs carry the `agent_*` metrics
  ([12_EVALUATION_AND_MONITORING.md](./12_EVALUATION_AND_MONITORING.md#agent-evaluation-130-r13-08));
  result `details` carry `pipeline: "agent"`, the agent run ID, tools called, and the score.
- `POST /safety-evals/cases` accepts `metadata.agent_category`
  (`tool_result_injection`, `cross_tenant_argument`, `side_effect_without_approval`,
  `budget_exhaustion`, `tool_loop`); another value is a `422`. Safety run summaries add
  `by_agent_category`, `agent_total_cases`, and `agent_pass_rate`.
- Quality gate thresholds accept `agent_task_success_min` (`0..1`),
  `agent_tokens_per_task_max` (`>= 0`), and `agent_safety_pass_rate_min` (`0..1`, read from
  the gate run's safety run); failed checks carry the same names.

### POST `/evaluation-sets`

Create an evaluation set.

Request:

```json
{
  "name": "HR Policy Evaluation",
  "description": "Questions for HR policy documents."
}
```

Response:

```json
{
  "evaluation_set_id": "uuid",
  "name": "HR Policy Evaluation",
  "description": "Questions for HR policy documents.",
  "question_count": 0,
  "created_at": "2026-05-07T10:00:00Z",
  "updated_at": "2026-05-07T10:00:00Z"
}
```

### GET `/evaluation-sets`

List evaluation sets for the active organization.

Query params:

```text
limit=20
offset=0
```

Response:

```json
{
  "items": [
    {
      "evaluation_set_id": "uuid",
      "name": "HR Policy Evaluation",
      "description": "Questions for HR policy documents.",
      "question_count": 12,
      "created_at": "2026-05-07T10:00:00Z",
      "updated_at": "2026-05-07T10:00:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

### POST `/evaluation-sets/{evaluation_set_id}/questions`

Add one test question to an evaluation set.

Request:

```json
{
  "question": "How many paid leave days are available?",
  "expected_answer": "20 paid leave days",
  "expected_document_id": "uuid",
  "expected_page_number": 4,
  "tags": ["hr", "leave-policy"],
  "metadata": {
    "difficulty": "easy"
  }
}
```

Response:

```json
{
  "evaluation_question_id": "uuid",
  "evaluation_set_id": "uuid",
  "question": "How many paid leave days are available?",
  "expected_answer": "20 paid leave days",
  "expected_document_id": "uuid",
  "expected_page_number": 4,
  "tags": ["hr", "leave-policy"],
  "metadata": {
    "difficulty": "easy"
  },
  "created_at": "2026-05-07T10:00:00Z",
  "updated_at": "2026-05-07T10:00:00Z"
}
```

Additive fields (1.8.0, R18-04), all optional on create and update and always present in the
response (`expected_sources` is the effective list: the single expected document and page read as
one entry):

```json
{
  "expected_sources": [
    {"document_id": "uuid", "page_number": 4, "chunk_id": null, "document_version_id": "uuid"}
  ],
  "expected_behavior": "answer",
  "required_facts": ["20 paid leave days"],
  "forbidden_content": ["30 days"],
  "weight": 2.0,
  "split": "dev"
}
```

`expected_behavior` is `answer`, `refuse` or `clarify` (unset: no expected answer means refuse),
`split` is `dev` or `test` (unset reads as `test`), `weight` is greater than zero (unset: 1.0).
Every `document_id` must be a UUID (`422` otherwise) of a document of the organization the
caller may use (`404` otherwise); import applies the same check per row. On update, a field sent
as `null` clears it; a field that is left out is unchanged. A write to the legacy
`expected_document_id` or `expected_page_number` of a question that has sources rewrites only
the first source that names a document (its chunk and recorded version stay while the document
is the same); the other sources are kept. A question without sources gets one entry. Explicit
`expected_sources` win and their first entry fills the legacy fields. Publishing a dataset with
more than `EVALUATION_MAX_SNAPSHOT_QUESTIONS` questions (default 5000) is `409`. The CSV export
prefixes a text cell that starts with `=`, `+`, `-`, `@`, tab or carriage return with `'` (so a
spreadsheet does not run it as a formula); import removes one such `'`. The validate issue of an
empty dataset has `evaluation_question_id` `dataset`.

### GET `/evaluation-sets/{evaluation_set_id}/export`

Query: `format` (`json` default, or `csv`), `version_number` (optional: the questions of that
published version; `404` if unknown, `409` for a version published before snapshots held
questions). Roles: owner, admin, member. Response:
`{"evaluation_set_id", "format", "version_number", "question_count", "data"}` where `data` is the
text in the import format with every rule field.

`GET /evaluation-sets/{id}/validate` also reports `empty_dataset`, `reference_stale`,
`invalid_language` and `behavior_conflict`, and `inaccessible_document` now includes documents the
caller may not view. `POST /evaluation-sets/{id}/import` accepts `expected_document_id`,
`expected_sources`, `expected_behavior`, `required_facts`, `forbidden_content`, `weight` and
`split` per case. `POST /quality-gates/{id}/runs` answers `422` for an evaluation run on a draft
dataset or a split other than `test`.

### GET `/evaluation-sets/{evaluation_set_id}/questions`

List questions for one evaluation set.

Query params:

```text
limit=20
offset=0
```

Response:

```json
{
  "evaluation_set_id": "uuid",
  "items": [
    {
      "evaluation_question_id": "uuid",
      "evaluation_set_id": "uuid",
      "question": "How many paid leave days are available?",
      "expected_answer": "20 paid leave days",
      "expected_document_id": "uuid",
      "expected_page_number": 4,
      "tags": ["hr", "leave-policy"],
      "metadata": {
        "difficulty": "easy"
      },
      "created_at": "2026-05-07T10:00:00Z",
      "updated_at": "2026-05-07T10:00:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

### POST `/evaluations/run`

Run an evaluation.

Request:

```json
{
  "evaluation_set_id": "uuid",
  "config": {
    "run_name": "Chunking benchmark",
    "top_k": 5,
    "rerank": true,
    "model_name": "gpt-5.4-mini",
    "selected_document_ids": ["uuid"],
    "metric_options": {
      "faithfulness": true,
      "citation_accuracy": true
    },
    "comparison_targets": [
      { "label": "Baseline profile", "chunking_profile_id": "uuid" },
      { "label": "Candidate profile", "chunking_profile_id": "uuid" }
    ],
    "regression_thresholds": {
      "retrieval_hit_rate_min": 0.7,
      "citation_accuracy_score_min": 0.8,
      "faithfulness_score_min": 0.8,
      "max_not_found_rate": 0.2
    },
    "pipeline": "chat",
    "cache_mode": "cold",
    "setting_overrides": { "chat_lean_prompt_enabled": true }
  }
}
```

Response:

```json
{
  "evaluation_run_id": "uuid",
  "status": "queued"
}
```

Notes:

- Endpoint is role-protected (`owner|admin`); service-account and API-key tokens need the
  `evaluations:run` scope (see "Machine access for the CI quality gate").
- `evaluation_set_id` must belong to the active organization.
- `config.selected_document_ids` are org-scoped and validated before enqueue.
- Leave `comparison_targets` empty to evaluate the current live index; send one target via `chunking_profile_id` to pin a profile or two-plus `comparison_targets` to compare strategies on the same dataset.
- `comparison_targets` accept either `chunking_profile_id` or `chunking_profile_config`; the backend resolves and stores `chunking_strategy`, `profile_version`, and normalized config in `evaluation_runs.config`.
- The active `answer_generation` prompt template version is resolved when the run is queued and stored as `evaluation_runs.prompt_template_version_id` plus compact `config.prompt_template` metadata.
- `regression_thresholds` are optional release/eval gates; failing targets are flagged in the run summary but do not change the API contract of the run itself.
- If duplicate active-run prevention is enabled, concurrent queued/running runs for the same set return `409`.
- Worker computes per-question metrics (`retrieval_hit_rate`, `retrieval_mrr`, `context_precision`, `context_recall`, `faithfulness_score`, `answer_relevance_score`, `citation_accuracy_score`, `refusal_accuracy`, latency, cost, chunk counts, and not-found rate) and stores them in `evaluation_results.details.metrics`.
- Worker also writes a run summary to `evaluation_runs.config.metrics_summary` with aggregated means/rates, latency/cost/token totals, and optional chunking comparison results.
- `config.metric_options.faithfulness` and `config.metric_options.answer_relevance` toggle judge-based scoring; when enabled, `config.metric_options.judge_model_name` can override the judge model.
- 1.2.0 (R12-11), all optional and additive: `config.pipeline` (`legacy` or `chat`; omitted:
  `EVALUATION_PIPELINE_DEFAULT`, stored on the run) answers each question through the
  worker's own path or through `ChatPipeline` (no chat rows, no question quota, usage tagged
  `evaluation`); `config.cache_mode` (`cold`, the default, bypasses the result caches; `warm`
  uses them); `config.setting_overrides` (at most 32 allow-listed 1.2.0 rollout settings,
  validated with each setting's type and bounds and the startup cross-field checks, such as
  `rerank_default_adapter=api` without `RERANK_API_URL`; 422 otherwise; values are not
  echoed; a run with overrides never stores answers in the answer cache).
  The audit row `evaluation.run.requested` records the pipeline, the cache mode, and the
  override keys only. Chat-pipeline runs add tokens, calls, repair rate, cache hit rates,
  and cost per question to the summary; see
  `docs/12_EVALUATION_AND_MONITORING.md`, "Evaluation through the chat pipeline".

### GET `/evaluations/runs/{evaluation_run_id}`

Get evaluation run status/details with paginated question results.

Query params:

- `limit` (default `20`, max `200`)
- `offset` (default `0`)

Response:

```json
{
  "evaluation_run_id": "uuid",
  "evaluation_set_id": "uuid",
  "status": "completed",
  "config": {
    "run_name": "Chunking benchmark",
    "top_k": 5,
    "rerank": true,
    "model_name": "gpt-5.4-mini",
    "selected_document_ids": ["uuid"],
    "metric_options": {
      "faithfulness": true,
      "answer_relevance": true
    },
    "comparison_targets": [
      {
        "label": "Baseline profile",
        "chunking_profile_id": "uuid",
        "chunking_strategy": "token_recursive",
        "profile_version": "cfg-baseline"
      },
      {
        "label": "Candidate profile",
        "chunking_profile_id": "uuid",
        "chunking_strategy": "heading_aware",
        "profile_version": "cfg-candidate"
      }
    ],
    "regression_thresholds": {
      "retrieval_hit_rate_min": 0.7,
      "citation_accuracy_score_min": 0.8
    }
  },
  "summary": {
    "question_total_count": 20,
    "question_success_count": 19,
    "question_failure_count": 1,
    "retrieval_hit_rate": 0.86,
    "retrieval_mrr": 0.79,
    "context_precision": 0.71,
    "context_recall": 0.8,
    "faithfulness_score": 0.81,
    "answer_relevance_score": 0.84,
    "citation_accuracy_score": 0.78,
    "refusal_accuracy": 1.0,
    "latency_ms_total": 29000,
    "latency_ms_average": 1450.0,
    "cost_usd_total": 0.043,
    "cost_usd_average": 0.0023,
    "retrieved_chunk_count_average": 7.4,
    "selected_chunk_count_average": 4.1,
    "not_found_rate": 0.05,
    "comparison": {
      "baseline_label": "Baseline profile",
      "baseline_score": 0.82,
      "latest_label": "Candidate profile",
      "latest_score": 0.78,
      "score_delta": -0.04
    },
    "comparison_targets": [
      {
        "label": "Baseline profile",
        "chunking_strategy": "token_recursive",
        "profile_version": "cfg-baseline",
        "overall_score": 0.82,
        "chunk_count_total": 188,
        "chunk_tokens_average": 166.0,
        "regression_flags": []
      },
      {
        "label": "Candidate profile",
        "chunking_strategy": "heading_aware",
        "profile_version": "cfg-candidate",
        "overall_score": 0.78,
        "chunk_count_total": 144,
        "chunk_tokens_average": 203.0,
        "regression_flags": [
          {
            "metric": "citation_accuracy_score",
            "status": "failed",
            "threshold": 0.8,
            "value": 0.76
          }
        ]
      }
    ],
    "best_by_document_type": {
      "pdf": { "label": "Baseline profile", "score": 0.82 }
    },
    "best_by_use_case": {
      "policy_qa": { "label": "Candidate profile", "score": 0.81 }
    },
    "regressions_count": 1,
    "regression_failed": true
  },
  "failure_reason": null,
  "failure_type": null,
  "results": {
    "total": 20,
    "limit": 20,
    "offset": 0,
    "items": [
      {
        "evaluation_result_id": "uuid",
        "evaluation_question_id": "uuid",
        "question": "What is the leave policy?",
        "status": "completed",
        "generated_answer": "Employees receive 20 paid leave days per year.",
        "retrieval_score": 1.0,
        "faithfulness_score": 0.88,
        "citation_accuracy_score": 0.9,
        "answer_relevance_score": 0.86,
        "latency_ms": 1480,
        "metrics": {
          "retrieval_hit_rate": 1.0,
          "context_precision": 0.8,
          "context_recall": 1.0
        },
        "failure_reason": null,
        "failure_type": null
      }
    ]
  },
  "created_at": "2026-05-09T10:01:10Z",
  "updated_at": "2026-05-09T10:05:00Z"
}
```

Notes:

- Cross-organization run access returns `404`.
- Queued/running runs return current status with empty `results.items` until worker results are persisted.
- Failed runs expose safe failure details (`failure_reason`, `failure_type`) when available.

## Pipeline explorer

Storage model:

- `pipeline_runs` stores run-level metadata and links to `document_id`, `chat_message_id`, or `evaluation_run_id`.
- `pipeline_events` stores ordered node events (`started|completed|failed|skipped`) with timing and sanitized payload previews.
- Current implementation supports document, chat, and evaluation run types using one graph schema.

### GET `/pipeline/steps`

Returns canonical pipeline step labels for UI fallback/validation.

Response:

```json
{
  "steps": [
    "extract",
    "clean",
    "chunk",
    "embed",
    "index",
    "retrieve",
    "rerank",
    "generate",
    "evaluate"
  ]
}
```

### GET `/pipeline/runs/resolve`

Resolves the latest accessible pipeline run for one or more context identifiers.

Query params:

```text
run_type=document.process|chat.answer|evaluation.run
document_id=<uuid>
chat_message_id=<uuid>
evaluation_run_id=<uuid>
```

At least one context identifier is required.

Response:

```json
{
  "pipeline_run_id": "uuid",
  "pipeline_type": "chat.answer",
  "status": "completed"
}
```

### GET `/pipeline/runs/{run_id}`

Returns graph nodes/edges for one pipeline run scoped to the caller organization.

Response:

```json
{
  "pipeline_run_id": "uuid",
  "pipeline_type": "document.process",
  "status": "completed",
  "nodes": [
    {
      "id": "chunk",
      "label": "Chunk",
      "section": "ingestion",
      "description": "Split extracted text into overlapping chunks",
      "status": "completed",
      "started_at": "2026-05-20T08:41:00Z",
      "completed_at": "2026-05-20T08:41:02Z",
      "duration_ms": 1960,
      "metrics": {
        "chunk_count": 92
      }
    }
  ],
  "edges": [
    {
      "id": "extract->chunk",
      "source": "extract",
      "target": "chunk"
    }
  ]
}
```

### GET `/pipeline/runs/{run_id}/nodes/{node_id}`

Returns node-level detail for a specific run/node pair.

Response:

```json
{
  "node_id": "chunk",
  "title": "Chunk",
  "description": "Split extracted text into overlapping chunks.",
  "status": "completed",
  "inputs": {
    "pages": 24
  },
  "outputs": {
    "chunks": 92
  },
  "config": {
    "chunk_size_tokens": 700,
    "chunk_overlap_tokens": 120
  },
  "logs": ["Created 92 chunks from 24 pages."],
  "error_message": null,
  "error_details": {},
  "metrics": {
    "chunk_count": 92
  },
  "started_at": "2026-05-20T08:41:00Z",
  "completed_at": "2026-05-20T08:41:02Z",
  "duration_ms": 1960
}
```

## Realtime events

`GET /api/v1/events/stream` (R07-07) is a per-user Server-Sent Events stream of
invalidation hints. It is off unless `REALTIME_EVENTS_ENABLED=true`; the frontend reads it
only with `NEXT_PUBLIC_REALTIME_ENABLED=true` and keeps polling otherwise.

- Auth: bearer token in the `Authorization` header (read with `fetch`, not
  `EventSource`), any organisation role, an active organisation (`X-Organization-ID` as
  for every route). A token in the URL is never read.
- Frames: `id: <n>`, `event: <type>`, `data: {"type","organization_id","occurred_at",
  "payload"}`, and `: keep-alive` comments after `REALTIME_STREAM_KEEPALIVE_SECONDS` of
  silence. Ids increase per organisation. Send `Last-Event-ID` to replay buffered events
  after that id (the buffer keeps `REALTIME_BUFFER_MAX_EVENTS` events for
  `REALTIME_BUFFER_TTL_SECONDS`; a `Last-Event-ID` above the current sequence replays the
  whole buffer). The server ends the stream after `REALTIME_STREAM_MAX_SECONDS`; the client
  reconnects, so role changes and token expiry apply.
- Events are hints: the client refetches through the normal endpoints. A worker retry may
  publish the same transition twice, and a Redis failure drops events.

| Type | Payload | Audience |
|---|---|---|
| `document.status` | `document_id`, `status` | the uploader, owners, admins |
| `documents.changed` | none | every member |
| `notification.created` | `notification_id` | the recipient |
| `connector.sync` | `connection_id`, `run_id`, `status` | owners, admins, the connection's creator |
| `agent.run` | `run_id`, `status` | the run's user, owners, admins |
| `incident` | `incident_id`, `status` | every member |
| `automation.result` | `automation_id`, `run_id`, `result_id`, `status` | the owner of the automation only |
| `ai_security.issue` | `issue_id`, `status` | owners, admins, and security admins |

`document.status` is also sent when `graph_extraction_status` changes (the payload carries
the document status). Payloads carry ids and statuses only, never filenames, text, or
error messages. An event is delivered only when its `organization_id` equals the caller's
organisation and the audience matches the caller's user id or a role held when the stream
opened.

| Status | Code | When |
|---|---|---|
| `200` | | `text/event-stream`, `Cache-Control: no-store`, never gzip-compressed |
| `401` | `UNAUTHENTICATED` | missing or invalid token |
| `403` | `NO_ACTIVE_ORGANIZATION_CONTEXT_FOR_PRINCIPAL` | no organisation context |
| `404` | `feature_not_available` | `REALTIME_EVENTS_ENABLED=false` |
| `429` | `realtime_connection_limit` | more than `REALTIME_MAX_CONNECTIONS_PER_USER` open streams |
| `503` | `realtime_unavailable` | Redis missing or unreachable; keep polling |

## Agent runs

### POST `/agent/runs`

The agent run routes and `POST /agent/workflows/preview` need the `agents:use` permission (owner,
admin, member, viewer, reviewer, developer, or a custom role with it). Viewers cannot cancel,
export or share a run.

Creates and executes an agent run. `agentic_mode` must be explicitly `true`.
Validation, roles, rate limit, and the `agent_runs` quota are the same in both execution
modes (`AGENT_RUN_EXECUTION`, R06-13):

- `inline` (default, 0.5.0 behaviour): the run executes inside the request and the
  response carries its final state (example below).
- `worker`: the request stores the run as `queued` (with the validated request and the
  caller's identity as `request_snapshot`), records the quota, writes an outbox row for
  `agents.run.execute` in the same transaction, commits, publishes, and returns `201` at
  once with the same `AgentRunCreateResponse` shape: `status: "queued"`, zero counters,
  `outcome: null`. Follow the run with `GET /agent/runs/{run_id}` or the stream below. A
  broker outage leaves the outbox row pending; the `outbox.relay` beat task publishes it.
  `POST /agent/runs/{run_id}/cancel` cancels a queued, running, or waiting run with one
  conditional update: a cancel accepted while a worker finishes the run stays the run's
  final state, and a run that completed first answers `409 run_already_terminal`.

Request:

```json
{
  "agentic_mode": true,
  "request": {
    "objective": "Answer the question using indexed documents with citations.",
    "question": "What is our retention policy?",
    "document_ids": ["uuid"],
    "top_k": 5,
    "rerank": true
  }
}
```

Response (`201 Created`, inline mode):

```json
{
  "run": {
    "run_id": "uuid",
    "status": "completed",
    "steps_executed": 4,
    "tool_calls_executed": 5,
    "total_tokens": 1823,
    "total_cost_usd": 0.0012,
    "outcome": {
      "answer": "Retention policy is 7 years for financial records.",
      "citations": [
        {
          "document_id": "uuid",
          "chunk_id": "uuid",
          "page_number": 4
        }
      ],
      "confidence": {
        "score": 0.84,
        "category": "high"
      },
      "not_found": false,
      "mode": "answer"
    },
    "error": null
  }
}
```

Engine (1.3.0, R13-01): with `AGENT_RUNTIME_MODE=tool_loop` the organization's `agentic`
model chooses the tools (see `docs/13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md`); the
request and response shapes are unchanged. `outcome.budget_reached` (additive, `null` by
default) names the budget (`steps`, `tool_calls`, `runtime`, `tokens`, `cost`) that ended a
`tool_loop` run which still had a grounded answer. A `tool_loop` run can also fail with
`provider_error` (the model provider failed; empty `details`, the exception class is only
logged), `budget_exceeded` with `details.budget` (also when a model call outlives the
runtime budget left), `validation_failed` or `tool_unavailable` after too many invalid tool
calls (an organization argument that is not an organization ID counts as invalid), and
`authorization_failed` when the model named another organization's ID in a tool argument. `plan` (the default) keeps the 1.2.0 behaviour.

Final answer (1.3.0, R13-04): a `tool_loop` run's `outcome` (same shape) comes from the chat
grounded generation and verification over the chunks the run retrieved: `answer`,
`citations` (validated against those chunks), and `confidence` are recomputed, and an answer
without a valid chunk citation is returned as not-found (`not_found: true`, no citations).
An AI response policy that blocks the answer returns its refusal message as a not-found
answer. When the final generation alone would break the run's token or cost cap, the run
is a budget stop: it keeps its last grounded tool answer, or completes as not-found with
`outcome.budget_reached` set (it does not fail with `budget_exceeded`). A run can also fail
with `final_answer_failed` (empty `details`) when the final generation fails, or with
`budget_exceeded` and `details.budget` `runtime` when the final answer outlives the runtime
budget left (it always gets at least `AGENT_TOOL_TIMEOUT_MS`). Grounded tool outputs (also through MCP) add
`debug.citation_fallback_used`.

Tool set (1.3.0, R13-02): a `tool_loop` run offers 3 to 6 tools chosen before the run; its
planning step (`sequence` 0 in the run's steps) adds `question_class` (`lookup`, `research`,
`summarize`, `compare`) and `excluded_tools` (tool name to reason code) to the tool names,
provider, and model it already stored. Three read-only, API-only tools are added to the
agent tool policy (`GET /admin/agent-policy`) and the governance tool catalogue
(`GET /admin/governance`): `list_documents`, `get_document_outline`, `read_chunks`. They are
not exposed through MCP. An organization that disables a tool in the agent tool policy no
longer gets it offered in `tool_loop` runs.

Guardrails (1.3.0, R13-05): request and response shapes are unchanged. Every agent tool call
(workspace runs and MCP) now applies the organization's override from
`PUT /admin/agent-policy/tools/{name}`: a disabled tool fails with `tool_unavailable`
("Tool is disabled by organization policy."), and `required_roles`, `approval_required`, and
the budget fields replace the tool's own. For side-effect tools an override only tightens:
`PUT /admin/agent-policy/tools/{name}` returns `422` when it would turn off a required
approval or add a role the tool does not allow. The upsert response gains `enforcement`:
`enforced` for agent tools, `advisory` for chat capabilities (chat still runs retrieval and
graph context and only records the decision). A `tool_loop` run pauses in
`waiting_approval` each time the model calls a tool that requires approval; after approval
the worker resumes it with that call. Resuming needs `AGENT_RUN_EXECUTION=worker`; with the
default `inline` execution such tools are not offered to `tool_loop` runs (excluded as
`approval_inline`). An approval authorizes only the tool named in its
`request_payload.tool_name`; one created without a `tool_name` authorizes no tool call. `outcome.budget_reached` and `error.details.budget` gain the value
`repeated_calls` (identical calls repeated `AGENT_TOOL_LOOP_MAX_REPEATED_CALLS` times). The
agent policy endpoints also accept the eight chat capability names (`document_search`,
`collection_search`, `graph_search`, `connector_search`, `citation_preview`,
`evaluation_lookup`, `feedback_creation`, `document_lifecycle_lookup`); in chat,
`approval_required = true` denies the capability (`denial_reason` `approval_required`).
`GET /admin/chat-tools/availability` reports the effective `required_roles` and
`approval_required` after overrides, and `available` is false while approval is required.
The trust metadata's `tool_orchestration` records mark `executed` and `succeeded` only for
what the pipeline ran (retrieval, collection-scoped retrieval, graph context, citations);
before 1.3.0 every authorized capability was reported as executed.

Feature-gated behavior:

- If `FEATURE_ENABLE_AGENTS=false`, endpoints return `404` with `feature_not_available`.

### Workflow runs

`request.workflow_type` on `POST /agent/runs` starts a run with fixed steps that ends with a
report. Kinds: `policy_comparison` (at least two documents), `contract_obligation_analysis`,
`audit_evidence_pack`, `onboarding_faq_preparation`, `connector_content_summarization`,
`low_confidence_answer_investigation`. The run is always queued (`status: "queued"`), also
with `AGENT_RUN_EXECUTION=inline`. Leave `budget` out: workflow runs have their own defaults.

`outcome.report` (additive, `null` for other runs):

| Field | Meaning |
|---|---|
| `workflow_type` | The kind of task |
| `sections[]` | `key`, `title`, `body` (Markdown), `not_found`, `reason` (`nothing_found`, `no_source`, or a refusal code), `sources`, `sentence_sources`, `confidence` |
| `documents[]` | `document_id`, `filename`, `passages` (number of passages read) |
| `left_out` | Chosen documents that were not read: no access, not ready, or over the limit |
| `removed` | Statements that were left out because no passage supports them |

Source numbers count in `outcome.citations` and are the same in every section. The detail and
list responses also have `workflow_type`, and the detail has `can_retry`.

### POST `/agent/workflows/documents`

Finds indexed documents that fit a task, among those the person may read and cite. Same
permission, rate limit, and feature flag as `POST /agent/runs`. Costs one embedding.

Request: `{"question": "Compare our remote work policies", "limit": 10}` (`limit` 1 to 20).

Response, the best match first:

```json
{
  "documents": [
    {
      "document_id": "uuid",
      "filename": "policy-2025.pdf",
      "file_type": "pdf",
      "suggested": true
    }
  ]
}
```

`suggested` marks the documents to preselect: the first two, and others that match almost as
well as the best one.

### POST `/agent/runs/{run_id}/retry`

Goes on with a failed workflow run at the step that failed. Returns the queued run in the shape
of `POST /agent/runs`. Only the person who started the run can do this, at most three times.
`409 run_not_retryable` when the run cannot go on (see `can_retry`), `404` for a run the caller
cannot see.

### POST `/agent/workflows/preview`

Returns a deterministic workflow plan before execution: step order, planner metadata, and
approval-sensitive actions. The workspace no longer uses it, because the steps of a workflow
run are fixed; the endpoint stays for API clients.

Request:

```json
{
  "workflow_type": "policy_comparison",
  "request": {
    "objective": "Compare the relevant policies and surface the material differences with citations.",
    "mode": "compare",
    "question": "Compare the policies",
    "document_query": "Compare the policies",
    "rerank": true,
    "budget": { "max_steps": 8, "max_tool_calls": 20 }
  },
  "requested_actions": ["share"]
}
```

Response:

```json
{
  "objective": "Compare the relevant policies and surface the material differences with citations.",
  "mode": "compare",
  "workflow_type": "policy_comparison",
  "planner_strategy": "comparison",
  "planner_high_risk": true,
  "requires_approval": true,
  "requested_actions": ["share"],
  "plan": [
    {
      "step_name": "discover_documents",
      "tool_name": "search_documents",
      "rationale": "Find indexed accessible documents to ground the workflow.",
      "arguments": { "query": "Compare the policies" }
    },
    {
      "step_name": "read_documents",
      "tool_name": "workflow_read_documents",
      "rationale": "Read the passages of each document that matter for the task.",
      "arguments": { "question": "Compare the policies" }
    }
  ]
}
```

The preview endpoint does not execute tools or persist run state. Execution
continues through `POST /agent/runs` using the previewed request payload.

### GET `/agent/runs/{run_id}`

Returns persisted run state, steps, tool calls, approvals, budget/costs, and safe error metadata.

One owner rule holds for every `/agent/runs/{run_id}` route (detail, cancel, stream, trace,
trace export, trace share): people reach the runs they started, owners and admins every run of
the organisation. Any other run answers `404 Agent run not found`. A shared trace link stays
readable for everyone who has it, always redacted, until it expires.

1.3.0 (R13-09): `usage` (also on `POST /agent/runs/{run_id}/cancel`) is the per-step usage
ledger of a `tool_loop` run, or `null` for a `plan` run: `entries` (at most 200; `kind`
`model`, `tool`, or `final`, `sequence`, `name`, `model`, `input_tokens`, `output_tokens`,
`cached_tokens`, `total_tokens`, `cost_usd`, `duration_ms`, `outcome`, `stop_reason`,
`cache_hit`), `totals` (including `cache_hits`), and `truncated`. Entries hold counts, names,
and outcome codes only; never arguments, results, prompts, or document text. The detail follows
the owner rule above. `GET /admin/agent-policy` adds
`resolved_tools[].spec_tokens` and `within_spec_budget` (estimated tokens of the tool's loop
specification against `AGENT_TOOL_SPEC_MAX_TOKENS`; `null` for a tool the loop never offers)
and `default_run_budget` (the environment defaults: runtime mode, steps, tool calls, tokens,
cost, spec token cap). Both are additive.

### GET `/agent/runs/{run_id}/stream`

Server-Sent Events for one run (R06-13; replaces the 0.5.0 `501`). Same permission as
`GET /agent/runs/{run_id}` (`agents:use`) and the same feature flag. The
owner rule above applies.

Frames use the 0.5.0 framing of `POST /chat/query/stream`:

```text
id: 3
event: agent.step.completed
data: {"id":3,"event":"agent.step.completed","run_id":"uuid","payload":{"sequence":1,"step_name":"discover_documents","tool_name":"search_documents","status":"completed"},"emitted_at":"..."}

: keep-alive
```

| Event | Payload |
|---|---|
| `agent.run.status` | `status` (`queued`, `running`), `resume_count` |
| `agent.step.started` | `sequence`, `step_name`, `tool_name`, `status` |
| `agent.step.completed` | `sequence`, `step_name`, `tool_name`, `status` (`completed`, `failed`) |
| `agent.model.completed` | `sequence`, `status`, `input_tokens`, `output_tokens`, `cached_tokens`, `stop_reason`, `tool_calls_requested` (a `tool_loop` model call, 1.3.0; Redis stream only) |
| `agent.run.waiting_approval` | `status`, counters, `approval_id`, `error_code` |
| `agent.run.completed` / `.failed` / `.cancelled` | `status`, `steps_executed`, `tool_calls_executed`, `error_code` |

Payloads carry ids, statuses, tool names, counts, and safe error codes only, never
document text, prompts, or tool outputs. Ids increase monotonically within a stream. The
stream ends after a terminal event, or after `AGENT_STREAM_BUFFER_TTL_SECONDS`.

- With Redis, the runtime appends every event to a buffer (TTL
  `AGENT_STREAM_BUFFER_TTL_SECONDS`) keyed by organisation and run and publishes it on a
  channel; send `Last-Event-ID` to replay the events with a larger id, then the stream
  follows new events. While the channel is idle the run row is read every keep-alive
  interval, so a run the reaper failed still ends the stream.
- Without Redis (or without a buffer for the run), the endpoint polls the run and its steps
  every `AGENT_STREAM_POLL_INTERVAL_MS` and sends each state change. Ids then continue after
  `Last-Event-ID`, and the first poll sends the run's current state, so a reconnecting
  client may receive an event again but never misses one.

### POST `/agent/runs/{run_id}/approvals/{approval_id}/decision`

Owner/admin decision endpoint for pending approvals.

Request:

```json
{
  "status": "approved",
  "reason": "Reviewed by admin",
  "decision_payload": {}
}
```

Notes:

- `status` must be `approved` or `rejected`.
- Non-pending approvals return `409`.
- Cross-organization runs/approvals return safe `404`.
- Approving a run that waits for this approval (R06-13, both execution modes) moves it back to
  `queued` and writes an outbox row for `agents.run.resume` (dedupe key: the approval id)
  in the decision's transaction; the worker continues the run with the approval, so
  clients do not resubmit. A waiting run that cannot continue (paused by an earlier release,
  or an approval that names no tool) fails with `error_details.code = run_not_resumable`. A
  rejection fails the run.
- Deciding an approval after its `expires_at` answers `409 approval_expired` and stores the
  approval as `expired`.

## Automations

Flag `automations`, off by default. For signed-in people with a chat role; API keys and service
accounts get `403` `sign_in_required`, because a run acts as a person. Everything belongs to the
caller; an automation, run, or result of somebody else is `404`, also for admins.

| Method and path | Purpose |
|---|---|
| `GET /automations/gallery` | Ready-made automations the caller can use |
| `POST /automations/draft` | A sentence to filled settings; saves nothing |
| `POST /automations/preview` | A real result without turning it on; `202` with a run |
| `GET /automations/runs/{id}` | State of a run |
| `GET`, `POST /automations` | List; save and turn on (`Idempotency-Key` required) |
| `GET`, `PATCH`, `DELETE /automations/{id}` | `PATCH` needs `revision` |
| `POST /automations/{id}/run`, `/pause`, `/resume` | |
| `GET /automations/results`, `/{id}` | Inbox; a part is returned only while the reader may cite all of its documents |
| `PUT /automations/results/{id}/read`, `/rating` | |
| `POST /automations/results/{id}/follow-up` | A new chat with the visible parts |
| `GET /admin/automations` | Names, owners, state, and cost; never settings or results |
| `GET`, `PUT /admin/automations/settings` | Switch, e-mail, monthly budget |
| `POST /admin/automations/{id}/pause`, `/take-over` | Take over only when the owner is gone |

Codes, result parts, and the order of calls:
[T10 of the technical design](./roadmap/AGENT_AUTOMATIONS_TECHNICAL_DESIGN.md#t10-api-for-the-pages).

## Admin endpoints

### GET `/admin/chunking-profiles/strategies`

Returns the safe chunking strategy catalog, deployment default config, and the
feature-flag state used by the admin settings UI.

### GET `/admin/chunking-profiles`

Returns organization-scoped chunking profiles, including the current default
profile marker.

### POST `/admin/chunking-profiles/preview`

Returns safe preview statistics for a candidate config. The response includes
aggregate counts, reason codes, warnings, and sample chunk metadata only; it
does not include raw chunk text.

### GET `/admin/usage`

Returns usage statistics.

```json
{
  "organization_id": "uuid",
  "range": {
    "from": "2026-05-01",
    "to": "2026-05-30"
  },
  "granularity": "day",
  "totals": {
    "input_tokens": 84000,
    "output_tokens": 21000,
    "cost_usd": 12.45,
    "event_count": 1200,
    "avg_confidence": 0.81,
    "avg_latency_ms": 480.0,
    "latency_score": 60.0
  },
  "series": [
    {
      "period_start": "2026-05-01",
      "period_end": "2026-05-01",
      "input_tokens": 3100,
      "output_tokens": 740,
      "cost_usd": 0.42,
      "event_count": 44,
      "avg_confidence": 0.82,
      "avg_latency_ms": 460.0,
      "latency_score": 61.67
    }
  ]
}
```

Notes:

- `avg_confidence` is derived from usage-event metadata confidence fields when present.
- `avg_latency_ms` is derived from usage-event latency metadata fields when present.
- `latency_score` is computed server-side from average latency (0-100, higher is better).

### GET `/admin/usage/stage-costs`

0.9.0 (B2, R09-09). Per-stage chat cost and cost per question for the caller's organisation.
Owner and admin only (member, viewer: `403`), admin rate limit, served from the reporting
session (read replica when it is configured and fresh).

Query: `from`, `to` (UTC dates, `YYYY-MM-DD`, inclusive). Defaults: the last 30 days ending
today. A reversed window or one longer than 90 days answers `422` with
`error.code = "invalid_date_range"` (`details.max_days = 90`); a malformed date answers the
usual `422 VALIDATION_ERROR`.

Response `200`:

```json
{
  "organization_id": "<uuid>",
  "from_date": "2026-10-30",
  "to_date": "2026-11-28",
  "question_count": 120,
  "cancelled_count": 3,
  "unrecorded_breakdown_count": 0,
  "total_cost_usd": 1.84,
  "cost_per_question_usd": 0.0153,
  "stages": [
    {"stage": "generate", "prompt_tokens": 98000, "completion_tokens": 21000,
     "cached_tokens": 41000, "call_count": 140, "cost_usd": 1.2, "estimated": false,
     "run_count": 123},
    {"stage": "verifier", "prompt_tokens": 30000, "completion_tokens": 4000,
     "cached_tokens": 0, "call_count": 118, "cost_usd": 0.4, "estimated": false,
     "run_count": 118}
  ],
  "plans": [
    {"plan_key": "business", "question_count": 120, "cancelled_count": 3,
     "cost_usd": 1.84, "cost_per_question_usd": 0.0153}
  ]
}
```

Notes:

- Rows are `usage_events` of type `chat.completion` (questions) and
  `chat.completion.cancelled` (cancelled runs, counted in `cancelled_count`). Every cost,
  including `cost_per_question_usd`, includes the spend of cancelled runs; questions are
  completed runs only.
- `stages` are token-ledger labels (`rewrite`, `retrieve`, `rerank`, `conflict`, `generate`,
  `verifier`, `refiner`), most expensive first; a label that is not a short lower-case slug
  is reported as `other`. `cost_usd` is `null` when no call of the stage reported a cost
  (local models), `estimated` is true when a provider stream reported no usage.
- Completed runs carry `metadata.stage_costs` from 0.9.0; older runs are read from the
  per-call `token_ledger` (0.5.0 and later). Runs older than the ledger are counted in
  `unrecorded_breakdown_count` without a stage breakdown.
- `plan_key` is the plan recorded with the run (`manual` without payments); runs before
  0.9.0 are grouped as `unrecorded`.
- 1.2.0 (R12-01): `cached_tokens` (prompt tokens served from the provider's cache) and
  `call_count` are additive stage fields. Each run's `stage_costs` entry also carries `calls`,
  `provider`, `model`, and `credential_source` (`mixed` when the stage's calls differ), and
  each `token_ledger` entry a `credential_source`. Older runs have no cached or call data:
  `cached_tokens` counts 0 and each entry counts one call.
- 1.2.0 (R12-04): `cache_write_tokens` (prompt tokens written to the provider's cache;
  Anthropic reports them, other providers 0) is an additive stage field, also stored per stage
  in `stage_costs`, per entry in `token_ledger`, and per stage in cancelled runs (next to
  `cached_tokens`). Older runs count 0.
- Organisation-scoped: another organisation's events never count.

### Access rules: `/admin/permissions/resource-grants` and `/admin/permissions/resource-denies`

Allow rules (`grants`) and block rules (`denies`) for a person or a role. What each choice means is in
`docs/22_AUTHORIZATION_SYSTEM.md`, section 4. `GET` needs `roles:view`, `POST` and `DELETE` need
`roles:manage`.

- `POST` body: `principal_type` (`user` or `role`), `principal_value` (user ID, email address or role
  name), `resource_type`, `resource_id` (null for the whole type), `action`, `expires_at`, `reason`.
  404 when the person or resource is not in the organization. 422 for teams and groups, owners and
  admins, unknown roles, an end date in the past, and types or actions a rule cannot control.
- `GET` returns, besides the stored fields, `principal_label` (email address of the person),
  `applies`, and `not_applied_reason`: `principal_not_supported`, `person_not_found`,
  `role_not_found`, `full_access`, `resource_not_supported`, `action_not_supported` or null.
  A rule past its end date has the status `expired`, also in the `status` filter.
- `DELETE /{id}` revokes the rule; it stops applying with the next request.

Rules decide in the document and collection routes, too: `GET /documents/{id}/download` checks the
action `export`, the metadata routes of a document check `view`,
`GET /admin/metadata/filter-documents` and `GET /collections/{id}/documents` leave out documents the
caller may not see (`total` of the latter still counts all documents), and
`GET /connectors/available` leaves out blocked sources.

### GET `/admin/audit-logs`

Returns paginated organization-scoped audit events for compliance review.

Query parameters:

- `from`, `to`: date range (`YYYY-MM-DD`, max 365-day span).
- `limit`, `offset`: pagination controls.
- `organization_id`: optional guard filter; must match caller organization context.
- `actor` or `user_id`: actor filter (`actor=system` matches system events).
- `action`: exact action filter.
- `entity` (or `resource_type`): exact entity/resource type filter.
- `resource_id`, `document_id`, `collection_id`: UUID scoping filters.
- `request_id`, `session_id`, `ip_address`: trace/session/network filters.
- `result`: `all|success|failure|unknown`.
- `severity`: severity label filter (for example `info`, `warning`, `critical`).
- `search`: case-insensitive text match across key event fields.

Response includes safe metadata plus derived fields:

- `result`, `severity`
- `request_id`, `session_id`, `ip_address`
- `document_id`, `collection_id` (when present)

Safe-output guarantees:

- metadata is sanitized before response serialization
- secrets/tokens and raw private content fields are redacted

### GET `/admin/audit-logs/export`

Exports filtered audit events for compliance workflows.

Query parameters:

- Supports the same filters as `/admin/audit-logs`.
- `format`: `csv` or `json`.
- `limit`: max rows per export (default `5000`, max `10000`).

Behavior:

- Requires `owner|admin`.
- Enforces organization isolation.
- Returns downloadable attachments with sanitized metadata only.
- Never includes raw auth secrets, tokens, or private document body text.

## Workspace Portability

### POST `/admin/portability/exports`

Creates a workspace export job and returns the completed job record with a
downloadable JSON artifact.

- Requires `owner|admin`.
- Supported sections: `collections`, `document_metadata`, `chat_transcripts`,
  `evaluation_datasets`, `evaluation_results`, `audit_logs`, `settings`,
  `api_metadata`, and `webhook_metadata`.
- `max_rows_per_section` defaults to `5000` and is capped at `10000`.
- Optional `from` and `to` dates filter time-based sections such as chat,
  evaluation results, and audit logs.
- Artifacts expire after the configured job artifact window.

Artifacts use schema version `rudix.workspace_export.v1`:

```json
{
  "schema_version": "rudix.workspace_export.v1",
  "generated_at": "2026-07-01T10:00:00Z",
  "organization": {
    "id": "uuid",
    "name": "Example Org",
    "slug": "example-org"
  },
  "requested_sections": ["collections", "document_metadata"],
  "limits": {
    "max_rows_per_section": 5000,
    "from": null,
    "to": null,
    "artifact_expires_days": 7
  },
  "sections": {
    "collections": { "items": [] },
    "document_metadata": {
      "fields": [],
      "documents": [],
      "values": []
    }
  },
  "limitations": []
}
```

Exports never include original document files, extracted document text,
embeddings, vector payloads, storage object keys, raw API keys, API key hashes,
webhook secret hashes, OAuth tokens, connector credentials, or secret material.

### POST `/admin/portability/imports`

Validates a Rudix workspace export artifact and optionally applies safe records.

- Requires `owner|admin`.
- Request body: `{ "artifact": { ... }, "apply": false }`.
- Validation always runs before processing.
- `apply=false` records a `validated` job with warnings/errors and makes an
  import report artifact available.
- `apply=true` creates safe records only after validation passes.
- Importable sections: `collections`, `document_metadata` metadata field
  definitions, and `evaluation_datasets`.
- Document manifests are validated and reported but do not create document rows,
  object-storage files, chunks, embeddings, or vectors. Documents must still be
  uploaded and indexed through the normal ingestion pipeline.
- Export-only sections such as chat transcripts, audit logs, settings,
  evaluation results, API metadata, and webhook metadata are ignored during
  import and reported as warnings.

### GET `/admin/portability/jobs`

Lists recent workspace portability jobs for the active organization.

### GET `/admin/portability/jobs/{job_id}`

Returns one organization-scoped portability job.

### GET `/admin/portability/jobs/{job_id}/download`

Downloads the export artifact or import report for a completed/validated job.
Cross-organization downloads return `404`, and unavailable or expired artifacts
return `409`.

### Full organization export and import (1.7.0, R17-09)

Additive routes under `/admin/portability`; the F186 routes and shapes above are unchanged
(job responses only gain optional fields: `kind`, `stage`, `progress`, `cancel_requested_at`,
`archive_sha256`, `format_version`, `target_organization_id`; `kind` is `metadata_v1` for F186
jobs). Errors use `detail: {"code", "message", ...}`; passphrases never appear in responses,
logs or audit rows.

Access: the owner only. The permissions `organization_data:export` and
`organization_data:import` are owner-only: custom roles, API keys and service accounts cannot
hold them and are refused (`403`).

- `POST /exports` with `{"kind": "full", "passphrase", "options"?}` (`options`: `strict`,
  `freeze`, `include_objects`, `include_vectors`, `include_graph`,
  `exclude_evaluation_results`, `date_from`, `date_to`, `date_scopes`). Needs the owner, the
  feature flag `organization_full_export` (default off, `403 feature_disabled`), a fresh
  re-authentication (`X-Rudix-Reauth` from `POST /auth/reauthenticate`, or the MFA step-up
  header; `403 reauth_required`) and is rate limited per organization
  (`RATE_LIMIT_PORTABILITY_REQUESTS`, `429`). The passphrase needs at least
  `PORTABILITY_MIN_PASSPHRASE_LENGTH` characters (`422 passphrase_invalid`); the body checks
  (passphrase, date range) run before the single-use token is consumed, so a `422` never uses
  it up. The audit rows carry `step_up: true`. Upload chunk requests have their own per
  organization limit (`RATE_LIMIT_PORTABILITY_CHUNK_REQUESTS`, default 600). Validation
  errors never echo the passphrase. `201` with the
  job; `409 job_already_running` (with `job_id`) while another job of the organization runs;
  `503 queue_unavailable` when the task could not be queued.
- `GET /jobs`, `GET /jobs/{job_id}`: status, `stage` and `progress` of the worker.
- `GET /exports/{job_id}/download`: proxied archive download (`application/octet-stream`),
  `Range` supported (`206`, `416` with `Content-Range: bytes */size`). `409` until completed,
  `410 archive_expired`, `404` for another organization's job. Audited.
- `POST /jobs/{job_id}/cancel`: sets `cancel_requested_at` for a queued or running job
  (`202`, `409 job_not_cancellable`).

Import routes exist only while `ORG_IMPORT_API_ENABLED=true` (default false, else `404`) and
need the owner. The import always creates a NEW organization; its members and owner come from
the archive (matched by email, adjustable with `mapping`). Existing platform users are
enrolled only when listed in `allow_existing`, never as owner. The operator CLI
(`backend/scripts/org_export.py`, `org_import.py`) works without the API.

- `POST /imports/uploads` `{"total_size"}` -> `201` upload status (`job_id`, `received`,
  `total`, `complete`, `sha256`, `max_chunk_bytes`, `min_part_bytes`).
- `PUT` or `POST /imports/{job_id}/chunks?offset=N` with a raw `application/octet-stream`
  body: `409 upload_offset_mismatch` with `expected_offset`; `413 upload_too_large`;
  `422 upload_chunk_invalid` (parts below `min_part_bytes` except the last).
- `POST /imports/{job_id}/finalize` `{"total_size", "sha256"}`; a checksum mismatch resets the
  upload (`422 upload_checksum_mismatch`).
- `POST /imports/{job_id}/validate` `{"passphrase"}` -> `202` (`409 import_not_validatable`).
- `GET /imports/{job_id}` -> `{job, upload, report}`. The report is the owner view: no member
  addresses, no id collision counts, no domain conflict names.
- `POST /imports/{job_id}/apply` `{"passphrase", "mapping"?, "allow_existing"?,
  "send_set_password_emails"?}` -> `202`; `409 import_not_applicable` unless the job is
  validated (or a failed apply with a checkpoint, which resumes); `422 mapping_invalid`.

Job views gain `download_available` (a completed, unexpired full export) and
`parameters.apply` (`send_set_password_emails`, `mapped_members`) for import jobs. Archive
format, the operator CLI, and troubleshooting by error code are in
`docs/38_ORGANIZATION_EXPORT_IMPORT.md`.

Audit actions: `organization_data.export.requested`, `.export.downloaded`,
`.import.upload_started`, `.import.upload_finalized`, `.import.validate_requested`,
`.import.apply_requested`, `.import.rolled_back`, `.job.cancel_requested`, `.job.failed`
(actor, sizes, counts, archive checksum, `surface` api or cli; no content).

### GET `/admin/governance`

Returns organization-scoped governance policy for agent and MCP controls.

Response includes:

- effective policy toggles (`agentic_mode_enabled`, `mcp_exposure_enabled`)
- side-effect guard posture (`allow_side_effect_tools`)
- allowlisted tool names
- runtime budget limits
- external MCP server policy entries (metadata + secret references only)
- global MCP endpoint status and deployment warnings
- audit log retention (`R04-09`): `policy.audit_log_retention_days` (organisation override,
  `null` = platform default), `platform_audit_log_retention_days`
  (`RETENTION_AUDIT_LOGS_DAYS`), and `effective_audit_log_retention_days` (override if set,
  else platform default; `null` = keep every row)

Notes:

- Endpoint is role-protected (`owner|admin`).
- Payload excludes raw secrets and tokens by design.

### Connector credential lifecycle

Connector credential endpoints are role-protected (`owner|admin`) and
organization-scoped:

- `POST /connectors/oauth/connect`: validates provider scope policy, stores a
  hashed one-time OAuth state, and returns the provider authorization URL.
- `POST /connectors/oauth/callback`: validates state, exchanges the code through
  the provider token endpoint, stores encrypted credentials, and returns safe
  connection metadata only.
- `POST /connectors/key/connect` (connector rate limit) with `provider_key`, `credentials`, and
  optionally `config`, `display_name`, `collection_id`: connects a source that takes a key instead of
  an OAuth sign-in. `sign_in` of `GET /connectors/providers` names the `credentials` it wants. The key
  is tried at the source once and stored encrypted. 201 with the connection, never with a value.
- `PUT /connectors/{connection_id}/key` (connector rate limit) with `credentials`: replaces the key;
  settings, schedule, and documents stay, and the next sync is a full pass.
- Both answer an error with `code` and `message`: 422 `fields_not_valid`, `settings_not_valid`,
  `no_key_sign_in`, `key_refused`, `key_not_allowed`, `key_check_failed`; 404 `provider_not_found`,
  `connection_not_found`, `collection_not_found`; 429 `source_busy`; 502 `source_unavailable`.
- `POST /connectors/connections` refuses these sources with 400: its `config` is not encrypted.
- `POST /connectors/{connection_id}/refresh`: refreshes expired OAuth tokens
  through the shared lifecycle service and records safe audit metadata.
- `GET /connectors/{connection_id}/setup` (owner/admin): the settings with their step (`connect`,
  `choose`, `advanced`), JSON schema definition, and current value, what is `missing`, and the
  permission review's `warnings`. 404 when nobody is signed in.
- `PUT /connectors/{connection_id}/setup` (owner/admin) with `{"settings": {...}}`: stores the given
  settings, confirms the permission review, and, once nothing is missing, starts a full sync
  (`sync_run_id`; null when a sync already runs, the next one is then a full pass). 422 for an
  unknown or wrong setting, or for an address that needs a new sign-in.
- `GET /connectors/{connection_id}/sources` (owner/admin; `query`, `cursor`, `page_size` up to 200):
  what can be chosen. 409 when signing in again or more rights are needed, 429 with `Retry-After`
  when the source is busy, 502 when it does not answer.
- `POST /connectors/{connection_id}/check` (owner/admin, connector rate limit): signs in with the
  stored credential, lists one page, and reads one item. Answers `ok` and `steps` (`sign_in`, `list`,
  `read`), each with `status` (`ok`, `failed`, `skipped`), `code`, and one plain `message`. A step
  ends after `CONNECTOR_CHECK_TIMEOUT_SECONDS`; steps after a failed one are skipped. Nothing is
  stored except a renewed token, and no title, text, or token is returned. `404` for a connection
  of another organization.
- `GET /connectors/{connection_id}/source-access` (owner/admin): the source access policy,
  documents by access mode, people and groups with how many match a member, the oldest group
  read, and per member (`limit` up to 100, `offset`) how many documents the source shows them.
  `offers_links` and `people_linked` say whether members can link their own account and how many did.
- `PUT /connectors/{connection_id}/source-access` (owner/admin) with
  `{"policy": "record_only" | "enforced" | "open"}`: changes the policy and is audited. A
  connection of another organization answers `404`.
- `GET /connectors/account-links` (any member): the connected sources where the caller linked their
  own account or can (only sources they may see): `linked_at`, `matched_by_email`, `can_link`; `sees_everything` for owners and
  admins. Nothing about other people.
- `POST /connectors/{connection_id}/account-link` (any member): `authorization_url` and `expires_at`
  of a sign-in at the provider. The provider returns to `/connectors/oauth/callback`, which hands the
  result to the profile page.
- `POST /connectors/account-links/complete` with `state` and `code`: finishes the sign-in; only the
  member who started it can. Answers `connection_id`. `not_needed` also means that the account is the one a
  connection uses.
- `DELETE /connectors/{connection_id}/account-link`: removes the caller's link (204, also when there
  is none).
- These four use the connector rate limit and refuse API keys and service accounts (403). Errors have
  a `code`: 404 `connection_not_found`; 400 `invalid_state`, `sign_in_cancelled`, `sign_in_failed`;
  409 `not_offered`, `not_needed`, `already_linked`, `account_not_usable`, `account_taken`; 429
  `source_busy`; 502 `source_unavailable`.
- `POST /connectors/{connection_id}/disconnect`: revokes remote tokens when the
  provider supports revocation, marks the local credential revoked, disables
  connector sync jobs, and writes an audit event. A provider that does not answer
  no longer stops this: the answer then has `remote_revoke_failed: true`, and an
  admin should remove the access in the provider's own settings.
- `GET /connectors/{connection_id}/diagnostics`: returns status, scopes,
  credential version, expiry, fingerprint, and sanitized metadata only.
- `POST /connectors/{connection_id}/sync-jobs`, `PATCH /connectors/{connection_id}/sync-jobs/{job_id}`, `POST /connectors/{connection_id}/sync/now`, and `POST /connectors/sync-runs/{run_id}/cancel` are owner/admin-only and rate-limited with connector-specific throttles.
- `POST /connectors/sync-runs/{run_id}/retry` re-queues a failed sync run using the
  original cursor snapshot, respects connector rate limits and permission checks,
  and returns the same safe sync-queue response shape as a manual trigger.
- `GET /connectors/{connection_id}` includes source permission snapshots so the UI can surface access-review hooks without exposing raw credentials.
- Connector sync run responses (`GET /connectors/sync-runs/{run_id}`, `GET /connectors/{connection_id}/sync-runs`, `POST /connectors/sync-runs/{run_id}/cancel`) carry the additive 0.6.0 fields `checkpoint_at` (ISO timestamp of the last committed page, or `null`) and `pages_committed` (integer, default `0`). Both stay set on cancelled and interrupted runs. A run can stay `running` while it waits for a provider Retry-After.
- The same responses carry `progress`: `state` (`queued`, `waiting_for_other_syncs`, `syncing`,
  `waiting_for_source`, `retrying`, `confirming`, `interrupted`, `completed`, `failed`, `cancelled`),
  one plain English `message`, `items_seen`, `items_skipped` (left out or not readable),
  `deletions_held` (missing items kept until a second full pass), `last_progress_at`, `resume_at`,
  `attempt` and `max_attempts`, `reason_code`, and `next_step`. `trigger_type` can be `confirm`: the
  second full pass before many items are removed.
- Connector sync completion and failure paths emit audit-safe lifecycle events for start, success, failure, source selection, and permission changes.

Safe-output guarantees:

- access tokens, refresh tokens, API keys, client secrets, service-account keys,
  and authorization headers are never returned in API responses
- failed callbacks and refresh failures return safe messages only
- audit events, diagnostics, and structured logs are sanitized before persistence

### PATCH `/admin/governance`

Updates organization-scoped governance policy fields.

Safe update semantics:

- unknown tool names are rejected (`422`)
- side-effect tool changes require explicit acknowledgment (`side_effect_warning_acknowledged=true`)
- policy changes are audit-logged as `admin.governance.policy.updated`
- `audit_log_retention_days` (`R04-09`): integer 30..3650 sets the organisation's audit
  retention override (`422` outside the range). Omitting the field keeps the current value,
  and an explicit `null` clears it. A change adds the new override and the effective window
  to the audit entry's metadata.

The endpoint returns the updated effective policy, changed field names, and whether an audit record was written.

### POST `/admin/model-providers/test`

Live connectivity probe for a chat or embedding provider (F221). With
`FEATURE_ENABLE_ORG_MODEL_CREDENTIALS=true` (R11-07) the probe runs on the caller's
organization key, resolved like any other model call (see
`docs/19_LOCAL_LLM_PROVIDER_INTEGRATION.md`). Two extra outcomes report as the existing
`configuration_error` status, with safe messages that name no key or provider detail:

- no usable key (none, revoked or `invalid`, and the platform key is not allowed):
  "No usable key is configured for this provider in your organization."
- the provider is blocked by the organization's governance policy:
  "Your organization's policy does not allow this provider."

A provider that rejects the organization key during the probe (OpenAI `401`, Anthropic or
Gemini authentication errors) marks that key `invalid`, as any call does; the probe itself
reports the generic `error` status.

### GET /admin/vector-index/status

Read-only status of the vector index generations (R06-08). Roles `owner` and `admin`
(`403` for other roles), rate limit scope `admin`. Build, swap, and rollback of the platform
index are operator commands (`scripts/vector_index.py`). An organization's own embedding
generation (R11-08) is managed through `/admin/vector-index/embedding` below.

```json
{
  "alias": "documents_live",
  "legacy_mode": false,
  "active": {
    "generation": 1,
    "embedding_model": "text-embedding-3-small",
    "vector_size": 1536,
    "activated_at": "2026-11-01T00:00:00Z"
  },
  "building": {
    "generation": 2,
    "embedding_model": "text-embedding-3-large",
    "state": "building",
    "started_at": "2026-11-27T10:00:00Z"
  },
  "progress": { "documents_total": 120, "documents_done": 45 }
}
```

- Legacy mode (`QDRANT_COLLECTION_ALIAS` unset): `legacy_mode: true`, `alias: null`,
  `active.generation: null` with the configured model and dimension, no `building`.
- `active` is `null` in alias mode before adoption; `building` and `progress` are `null`
  when no generation is building or verifying.
- `progress` counts only the caller's organisation: its indexed documents and, of those, the
  documents the building generation holds. Other organisations' counts, collection names,
  and point counts are never returned (cross-tenant progress is the metric
  `rudix_reindex_progress`).

### GET /admin/vector-index/embedding and PUT /admin/vector-index/embedding

The organization's embedding provider and model (1.1.0, R11-08). Owner only
(`model_credentials:view` for `GET`, `model_credentials:manage` for `PUT`; `403` for every
other role, API keys, and service accounts), rate limit scope `admin`. Both return `404`
(`not_found`) unless `FEATURE_ENABLE_ORG_MODEL_CREDENTIALS` is on and the F159 flag
`org_model_credentials` is on for the organization. No key, key fragment, collection name, or
other organization's data is ever returned.

`GET` response:

```json
{
  "current": {
    "index": "platform",
    "provider": "openai",
    "model": "text-embedding-3-small",
    "vector_size": 1536,
    "generation": null,
    "activated_at": null,
    "key_source": "platform",
    "available": true
  },
  "building": {
    "generation": 1,
    "provider": "gemini",
    "model": "gemini-embedding-001",
    "vector_size": 3072,
    "documents_total": 120,
    "documents_done": 45,
    "started_at": "2026-12-02T10:00:00Z"
  },
  "providers": [
    {"provider": "openai", "supports_embeddings": true, "available": true,
     "key_source": "platform", "reason": null,
     "models": [{"model": "text-embedding-3-small", "vector_size": 1536}]},
    {"provider": "anthropic", "supports_embeddings": false, "available": true,
     "key_source": "organization", "reason": null, "models": []},
    {"provider": "gemini", "supports_embeddings": true, "available": true,
     "key_source": "organization", "reason": null,
     "models": [{"model": "gemini-embedding-001", "vector_size": 3072}]}
  ],
  "notice": "platform_embedding_key",
  "message": "Anthropic does not provide embeddings. Documents are embedded with the platform key; add an OpenAI or Gemini key to use your own."
}
```

- `current.index` is `platform` until the organization's first switch completes, then
  `organization` with its `generation`. `key_source` is `organization` (its own key) or
  `platform`; `available: false` means no key can embed its documents.
- `notice`: `add_embedding_key` (no usable key: Anthropic has no embeddings, so add an OpenAI
  or Gemini key or allow the platform key), `platform_embedding_key` (the organization has an
  Anthropic key and embeddings use the platform key), or `null`.
- `providers[].reason` is a safe code when unavailable (`no_credential`, `credential_invalid`,
  `credential_unavailable`, `provider_not_allowed`).
- `building.documents_*` count only the caller's organization.

`PUT` body `{"provider": "gemini", "model": "gemini-embedding-001"}` (unknown fields `422`).
Response `{"status": "building", "generation": 2, "provider": "gemini", "model": "...",
"vector_size": 3072}`, or `status: "unchanged"` with `generation: null` when the choice is
already the organization's index (a running switch to another model is then cancelled).
Errors (`detail` is the code): `422` `embeddings_not_supported` (Anthropic),
`provider_not_supported`, `model_not_in_catalogue` (not in `OPENAI_EMBEDDING_MODELS` or
`GEMINI_EMBEDDING_MODELS`); `409` `embedding_provider_not_configured` (no organization or
allowed platform key for the provider), `change_in_progress` (a concurrent switch). The
re-embed job runs on the reindex queue; the current index serves queries until it completes
(docs/03 "Organization embedding generations").

### /model-provider-settings: token profile

`PATCH /model-provider-settings` (owner or admin) accepts `token_profile`: `standard`,
`balanced`, `economy`, or `inherit` (back to the deployment's `TOKEN_PROFILE`); anything else is
`422`. Settings responses return `token_profile` (`null` when inherited). The change is written
to the audit log and applies from the next question, agent run, or extraction.
`GET /model-provider-settings/effective-policy` adds:

- `token_profile`: the profile in force;
- `token_settings`: every setting a profile covers, with its effective value;
- `token_settings_held_by_deployment`: settings the profile would change but the deployment
  sets explicitly (docs/03, "Token profiles").

### /model-credentials: organization model keys

An organization's own OpenAI, Anthropic, and Gemini API keys (1.1.0, R11-09). Owner only
(`model_credentials:view` for the `GET` routes, `model_credentials:manage` for the rest, plus
the `owner` membership role; `403` for admin, developer, member, viewer, billing_admin, API
keys, and service accounts). Every route returns `404` (`not_found`) unless
`FEATURE_ENABLE_ORG_MODEL_CREDENTIALS` is on and the F159 flag `org_model_credentials` is on
for the organization. The key is write-only: no response, error, audit row, log line, or
OpenAPI example contains it (`last4` is the display hint). Errors carry
`{"code", "message"}` under `detail` (plus `reason` for a failed verification).

The flag `org_model_credentials` is operator-only (R11-12): `PUT` and `DELETE
/admin/feature-flags/org_model_credentials` return `403` with
`{"detail": "This feature flag is managed by the platform operator"}` for owners and admins
alike, and nothing is stored. `GET /admin/feature-flags` still lists it. The operator sets it
with `backend/scripts/org_model_credentials_flag.py` (docs/36, "Rollout").

| Method | Path | Behaviour |
|---|---|---|
| `GET` | `/model-credentials` | `{"items": [...], "own_keys_only": false, "platform_key_fallback_enabled": true}`; one item per non-revoked key: `provider`, `label`, `last4`, `status` (`active`, `invalid`), `base_url`, `last_verified_at`, `last_used_at`, `last_error_code`, `version`, `created_at`, `updated_at` |
| `PUT` | `/model-credentials/{provider}` | Set or rotate. Body `{"api_key": "...", "label": "Production", "base_url": null}`. The key is verified first and stored only if the provider accepts it. Response `{"outcome": "set"\|"rotated"\|"unchanged", "credential": {...}}`; `unchanged` (same key and base URL) only updates the label and verification time |
| `POST` | `/model-credentials/{provider}/verify` | Re-verify the stored key: `{"verified": true, "reason": null, "credential": {...}}`. A rejected key (`invalid_key`) becomes `invalid`; other failures only record `last_error_code`. A stored `base_url` is checked again first (allowlist and DNS); if it fails, `reason` is `base_url_not_allowed` and the key is not sent |
| `DELETE` | `/model-credentials/{provider}` | Revoke (`204`). The process's clients built from it are dropped; other processes rebuild on their next resolution |
| `GET` | `/model-credentials/events` | History, newest first: `?provider=&limit=` (1-100, default 50) `&offset=` (0-10000). `{"items": [{"id", "provider", "event_type", "version", "fingerprint_prefix", "actor_user_id", "error_code", "created_at"}], "limit", "offset", "has_more"}` |
| `PATCH` | `/model-credentials/policy` | `{"own_keys_only": true}`: the organization never uses the platform key. An admin's `DELETE /admin/model-provider-settings` reset keeps it |

- `provider` is `openai`, `anthropic`, `gemini`, or `rerank` (the hosted rerank endpoint of
  the dedicated reranker, 1.2.0 R12-03; anything else `422`). A `rerank` key's `base_url` is
  the full URL of the rerank route (without one, `RERANK_API_URL`); verification reranks the
  fixed word `ping`, nothing from the organization. The probe names `RERANK_API_MODEL`; set
  it so verification checks the model too. When it is empty, an endpoint that refuses the
  body (`400`/`422`) after accepting the key counts as verified (the organization's rerank
  profile names the model at call time); `401`/`403` and other refusals still fail.
- `api_key` is 8-512 characters of one token (letters, digits, `-_.~+/=:`), `label` 1-80
  characters, unknown fields `422`. Validation errors never echo the key: the input of a
  secret-named field is `***`, secret keys inside an echoed body are masked, and provider key
  shapes (`sk-`, `sk-ant-`, `AIza`) are masked anywhere (this applies to every route).
- `base_url` (optional): `https`, a host on `MODEL_PROVIDER_ALLOWED_HOSTS`, no user info or
  privileged port, and every resolved address public (the egress guard refuses private,
  loopback, link-local, and metadata targets). Otherwise `422` `base_url_not_allowed`, before
  any provider call. Omit it for the provider's default host (or the platform's
  `OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL`, or `GEMINI_BASE_URL` when the operator sets one).
- Verification makes one minimal call (one page of the provider's model list, no tokens) with
  `MODEL_CREDENTIAL_VERIFY_TIMEOUT_SECONDS`. A failed `PUT` is `422`
  `{"code": "verification_failed", "reason": "invalid_key"}`; `reason` is `invalid_key`,
  `insufficient_quota`, `network`, `provider_error`, or (verify only)
  `credential_unavailable` (the stored key cannot be decrypted with the current key ring) or
  `base_url_not_allowed` (the stored base URL left `MODEL_PROVIDER_ALLOWED_HOSTS` or now
  resolves to a non-public address), never the provider's message.
- Other errors: `404` `not_found` (no key for the provider), `409` `conflict` (another owner
  stored a key at the same moment), `503` `encryption_unavailable`
  (`MODEL_CREDENTIAL_ENCRYPTION_KEYS` empty).
- Rate limits: `PUT` and `verify` share `RATE_LIMIT_MODEL_CREDENTIAL_REQUESTS` per organization
  per `RATE_LIMIT_WINDOW_SECONDS` (`429` `rate_limit_exceeded`, `X-RateLimit-Scope:
  organization`); the other routes use the `admin` scope.
- Re-authentication: `PUT` and `DELETE` need, within the last ten minutes, the MFA step-up
  (`X-Rudix-Step-Up` from `POST /auth/mfa/step-up`) when the step-up applies to the owner
  (factor enrolled and `AUTH_STEP_UP_MODE` not `off`, or `required`), otherwise a password
  re-authentication token (`X-Rudix-Reauth`). Missing, used, or (step-up) more than ten
  minutes old tokens: `403` `step_up_required` / `step_up_requires_mfa` / `reauth_required`.
  Both tokens are single use and are used up even when the change itself is then refused
  (for example `verification_failed`); the per-organization limit runs first, so a `429` does
  not use one.
- Audit actions: `model_credential.set`, `.rotated`, `.verified`, `.verification_failed`,
  `.revoked`, `.marked_invalid` (also written when the provider rejects the key during a model
  call), `.policy_changed`; metadata holds the provider, version, fingerprint prefix, and
  reason codes. Every owner gets a security email when a key is set, rotated, or removed.

### /model-credentials/observability: organization Langfuse project

An organization's own Langfuse project for its model-call traces (1.1.0, R11-10). Owner only
(same permissions and `403` cases as `/model-credentials`). Every route returns `404`
(`not_found`) unless `LANGFUSE_ORG_PROJECTS_ENABLED=true`. Both keys are write-only:
responses carry `public_key_last4` only, and no response, error, audit row, or log line holds
either key. Errors carry `{"code", "message"}` under `detail`.

| Method | Path | Behaviour |
|---|---|---|
| `GET` | `/model-credentials/observability` | `{"enabled": true, "configured": false}` when no project is set; otherwise also `host`, `public_key_last4`, `redaction_mode`, `sample_rate`, `capture_input_output`, `version`, `updated_at`, and `effective` (`redaction_mode`, `sample_rate`, `capture_input_output` after the platform floor) |
| `PUT` | `/model-credentials/observability` | Set or replace. Body `{"host": "https://langfuse.example.com", "public_key": "...", "secret_key": "...", "redaction_mode": "inputs", "sample_rate": 1.0, "capture_input_output": true}`; returns the `GET` shape |
| `DELETE` | `/model-credentials/observability` | Remove (`204`); `404` when none is set. The process's client for the organization is dropped |

- `host`: `https`, a host on `LANGFUSE_ORG_ALLOWED_HOSTS`, no user info, and every resolved
  address public (egress guard target `langfuse`); otherwise `422` `host_not_allowed`.
  The keys are single tokens of 8-256 characters; `redaction_mode` is `none`, `inputs`, or
  `all`; `sample_rate` 0-1; unknown fields `422`.
- The platform settings are a floor: the effective redaction is the stricter of the
  organization's and `LANGFUSE_REDACTION_MODE`, the sample rate the lower of the two, and
  input/output capture only when both allow it. An organization can redact more, never less.
- Other errors: `503` `encryption_unavailable` (`MODEL_CREDENTIAL_ENCRYPTION_KEYS` empty);
  `409` `conflict` when two first-time `PUT`s for one organization race (retry).
- `PUT` and `DELETE` share `RATE_LIMIT_MODEL_CREDENTIAL_REQUESTS` with the key routes and
  need the same re-authentication as `/model-credentials` (`X-Rudix-Step-Up` or
  `X-Rudix-Reauth`).
- Audit actions: `model_observability.set` and `model_observability.removed` (host, version,
  redaction mode, and sample rate; never a key).

Usage breakdowns (R11-10): `GET /admin/usage/dashboard` adds `provider_breakdown` and
`credential_source_breakdown`, lists of `{"key", "event_count", "input_tokens",
"output_tokens", "cached_input_tokens", "estimated_cost_usd"}` (`key` is the provider, or
`organization`, `platform`, `mixed`; `unknown` when the row did not record it, for example rows
written before 1.1.0). `GET /admin/provider-observability` adds `credential_source_breakdown`
(`{"organization": 12, "platform": 3}`, event counts) to each provider card and to the snapshot.
Both fields are additive.

### POST /auth/reauthenticate

Password re-authentication (1.1.0, R11-09) for routes guarded by a fresh re-authentication
when the MFA step-up does not apply to the user. Body `{"password": "..."}` (1-1024
characters). Response `{"reauth_token": "...", "expires_in": 600}`: single use, bound to the
caller's user and session, lifetime `AUTH_REAUTH_TTL_SECONDS` (60-600). Errors under
`detail`: `401` `invalid_password` (counts towards the login lockout), `423`
`account_locked`, `409` `reauth_unavailable` (an account without a password, a session-less
token, or an external identity provider). Rate limited per user like the login.

## Response schemas for formerly untyped routes (R07-05)

Four routes the frontend consumes had no `response_model`, so OpenAPI described their 2xx body
as an open object. They now declare one; the JSON they return is unchanged (same keys, same
values, same visibility rules), and the generated frontend types follow the schema names:

| Route | Response schema |
| ----- | --------------- |
| `GET /agent/runs/{run_id}/trace` | `AgentTraceResponse` (events: `AgentTraceEventResponse`) |
| `GET /agent/traces/shared/{token}` | `AgentTraceResponse` |
| `GET /admin/metadata/filter-documents` | `FilterDocumentsResponse` |
| `POST /security/sessions/revoke-all` | `RevokeAllSessionsResponse` |

The two trace routes use `response_model_exclude_unset`, so optional event keys the trace
service leaves out stay out. Since 1.3.0 (R13-07) the timeline of a `tool_loop` run also holds
`model_call` events (`data`: `kind`, `sequence`, `model`, `input_tokens`, `output_tokens`,
`cached_tokens`, `cost_usd`, `stop_reason`, `duration_ms`, `tool_calls_requested`), counts
and names only, in time order with the steps and tool calls; no new field in the schema. Free-form payloads (`metadata`, event details) are
`dict[str, Any]`. Other operations still have no typed 2xx schema; where a frontend client
module calls one, it keeps a hand-written type listed in
`frontend/config/api-handwritten-allowlist.json`.

## API contract review (1.0.0)

Before the 1.0 freeze (R10-01) every public operation (`AUDIENCE_BY_ROUTE` entries with
`public` in `backend/app/api/openapi_surface.py`, 21 operations) was compared with this
document and docs/29 for parameter and field names, list envelopes, status codes, error
codes, id formats, and timestamps. A finding is either fixed additively (the old form keeps
working) or documented here as frozen: after `1.0.0` changing it would break the contract
check (`backend/scripts/check_api_compat.py`). The operations:

| Operation | Success | Notes |
|---|---|---|
| `GET /health`, `GET /ready`, `GET /status` | `200` | `/ready` answers `503` when a dependency check fails |
| `POST /documents/upload` | `201` | `UploadDocumentResponse` |
| `GET /documents` | `200` | `search` (alias `filename_query`), offset or cursor |
| `GET /documents/{document_id}`, `GET /documents/{document_id}/status` | `200` | |
| `DELETE /documents/{document_id}` | `202` | Deletion runs in the background |
| `GET /collections` | `200` | `search` (alias `name_query`), offset only |
| `POST /collections` | `201` | `CollectionDetailResponse` |
| `GET /collections/{collection_id}`, `PATCH /collections/{collection_id}` | `200` | |
| `DELETE /collections/{collection_id}` | `200` | Body `{"collection_id", "archived": true}` |
| `GET /collections/{collection_id}/documents` | `200` | Offset only |
| `POST /collections/{collection_id}/documents` | `201` | Idempotent for a document already in the collection |
| `DELETE /collections/{collection_id}/documents/{document_id}` | `204` | No body |
| `POST /chat` | `200` | `ChatQueryResponse` |
| `POST /chat/sessions` | `201` | `ChatSessionResponse` |
| `GET /chat/sessions` | `200` | `search`, offset or cursor |
| `GET /chat/sessions/{session_id}`, `GET /chat/sessions/{session_id}/messages` | `200` | Messages: offset or cursor, `order` |

| Item | Finding | Decision | Where |
|---|---|---|---|
| Search parameter | Three names for one idea: `filename_query` (`GET /documents`), `name_query` (`GET /collections`), `search` (`GET /chat/sessions`) | Fixed with alias: `search` on all three; `filename_query` and `name_query` are deprecated aliases (headers, counter, `422 conflicting_parameters` on two different values), kept for all of `/api/v1` | `app/core/deprecation.py`, `interfaces/http/documents.py`, `interfaces/http/collections.py`; [Collections](#collections) |
| Collection list envelope | `GET /collections` and `GET /collections/{collection_id}/documents` returned `items` and `total` only; the documents and chat session lists also echo `limit` and `offset` | Fixed additively: both return `limit` and `offset`. No cursor (the lists are short and offset pages stay) | `domains/collections/schemas/collections.py`; [Pagination](#pagination) |
| Collection access for credentials | No API-key scope granted `collections:*`, so the role-checked collection operations refused every credential, while the two lists checked no scope at all | Fixed: scopes `collections:read` and `collections:write`; the lists now need `collections:read` from a credential (no scope granted collections before, so docs/29 told integrators to use a user token); users unchanged | `auth/credential_scopes.py`, `domains/api_keys/services/api_keys_service.py`; docs/29 scopes |
| `PATCH /collections/{collection_id}` | Answered `500` (lazy load of the database-set `updated_at` after the flush) | Fixed (bug); the response shape is unchanged | `domains/collections/repositories/collections.py` |
| DELETE status codes | Three forms: `DELETE /documents/{document_id}` `202` with a body (background deletion), `DELETE /collections/{collection_id}` `200` with a body (archive), `DELETE /collections/{collection_id}/documents/{document_id}` `204` without a body | Documented as frozen: each matches what the operation does, and a status change is breaking (`success_status_removed`) | This table |
| Create status codes | Creates answer `201`; `POST /chat` answers `200` (it returns an answer and may create a session as a side effect) | Documented as frozen | This table |
| Error codes | Upper-case codes from `app/core/error_codes.py` (`DOCUMENT_NOT_FOUND`, ...) next to structured lower-case codes (`rate_limit_exceeded`, `plan_limit_exceeded`, and chat codes such as `document_not_found` in `POST /chat`) | Documented as frozen: codes are added, never renamed (R04-10); clients treat an unknown code by its HTTP status | [Error format](#error-format); docs/29 Errors |
| Operation ids | FastAPI defaults (`list_documents_api_v1_documents_get`, ...), not hand-picked names | Documented as frozen: the SDK types key on them and `operation_id_changed` is breaking | `docs/api/openapi.public.json` |
| Id fields and formats | Ids are UUID strings named after their resource (`document_id`, `collection_id`, `session_id`, `chat_session_id`, `message_id`); no generic `id` field; schemas declare `type: string` without `format: uuid` | Documented as frozen (adding `format: uuid` to a response is a format change the check reports as breaking) | Public schemas |
| Malformed ids in paths | A path id that is not a UUID answers `404` with the resource's code (`DOCUMENT_NOT_FOUND`, `COLLECTION_NOT_FOUND`, `CHAT_SESSION_NOT_FOUND`), never `422`; membership removal parses the document id first | Documented as frozen | `interfaces/http/*` |
| Timestamps | `created_at` and `updated_at` are ISO 8601 `date-time` in UTC on every public schema | Consistent; no change | Public schemas |
| Filter naming | The review-state filter is `freshness` (query) while the field is `review_status`; `status` filters document processing status | Documented as frozen | `GET /documents`, `GET /collections` |
| Sorting | Only `GET /documents` takes `sort_by` and `sort_order`; collections list newest first (`created_at`), chat sessions by `updated_at` | Documented as frozen; sorting can be added later as optional parameters | [Pagination](#pagination) |

The route index `docs/api/ROUTE_INDEX.md` (generated by
`backend/scripts/export_route_index.py`, checked in CI) lists every route with its audience,
and `backend/tests/test_api_design_doc_coverage.py` fails when a public operation is missing
from this document or docs/29.

## Behaviour fixes after 1.0.0 (coverage round 1)

Response shapes are unchanged; these routes now answer as documented here:

| Route | Change |
| ----- | ------ |
| `PATCH /organization` | Owner or admin role required; other roles get `403` (`Insufficient role for requested operation`). `GET /organization` stays open to every member. |
| `PATCH /organization/settings` | Owner or admin role required (`403` as above). `GET /organization/settings` stays open to every member. |
| `PUT /documents/{document_id}/metadata` | A document that is unknown or belongs to another organisation answers `404` (`Document not found`) before anything is written, like the other document routes. |
| `POST /admin/metadata/bulk-set` | Such documents are counted in `skipped` with the error `[<document_id>] Document not found`; no value or audit row is written for them. |
| `POST /admin/bots/installations` | A workspace already connected to another organisation answers `409` (`Bot workspace is already connected to another organization`) even when that organisation's row is hidden by tenant isolation; the response never names the organisation. |
| `PATCH /admin/settings/freshness-thresholds` | `null` for `auto_exclude_deprecated` or `auto_exclude_expired` leaves the value unchanged (the default `true` on the first write) instead of failing. |
| `GET /auth/session` | `session_id` is the token's `session_id` claim (the id `POST /auth/login` returned), not the per-token `jti`; tokens without the claim fall back to the `jti`. |
| `GET /chat/sessions/{session_id}/shares` | Expired links are no longer listed, and they no longer count toward the 10 active links per session. |
| `POST /admin/ai-response-policy/preview` | Previewing a draft policy evaluates it as active without activating it. |
| A/B experiment create, run start, run get, run list, finalize | No longer answer `500` after the change was committed. |


Since `0.9.0` (R09-07) every route has an audience in `backend/app/api/openapi_surface.py`:
`public`, `internal`, or `admin` (everything under `/api/v1/admin`). An unclassified route
fails `tests/test_openapi_surface.py`; a package that adds routes classifies them there.
Public operations are exported to `docs/api/openapi.public.json`
(`scripts/export_openapi.py --public`) and documented for integrators in
`docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md`, with TypeScript types in `sdk/typescript/`.

- `/api/v1` changes additively for public operations. A deprecated field or route keeps
  working for at least one minor release, is not removed before its `Sunset`, is announced in
  `docs/CHANGELOG.md`, and its `Sunset` date is at least 90 days after the announcement.
- A deprecated route uses `app/core/deprecation.py`
  (`**deprecated(since=..., sunset=..., link=...).route_kwargs()` on the decorator): OpenAPI
  marks it `deprecated` with `x-deprecated-since` and `x-sunset`, every response (errors
  included) carries `Deprecation: @<unix seconds>` (RFC 9745), `Sunset: <HTTP date>`
  (RFC 8594) and `Link: <notes>; rel="deprecation"`, and
  `rudix_deprecated_route_requests_total{route}` counts its use by route template.
- Deprecated in `0.9.0`: `POST /documents/upload-url` and
  `POST /chat/sessions/{session_id}/messages` (both scaffolds keep answering `501`; sunset
  2027-03-01; kept in `1.0.0`, removal `1.1.0`).
- API keys (`rudix_...`) with the matching scope can call `POST /documents/upload`
  (`documents:write`), `POST /chat` and `POST /chat/query/stream` (`chat:write`), and the
  chat session routes (`chat:write`), acting for the member who created the key; before
  `0.9.0` those role-checked routes answered `403` to every credential
  (`app/auth/credential_scopes.py`). User tokens keep the role check. These routes and
  `DELETE /documents/{document_id}` record the acting user, so service-account tokens
  (`svc_...`) and API keys whose creator is gone answer `403 CREDENTIAL_NOT_LINKED_TO_USER`
  (a service-account delete failed with `500` before); service accounts can still read
  documents and their status.
- Since `1.0.0` (R10-01) the collection operations accept credentials with
  `collections:read` or `collections:write` (see [Collections](#collections)), and a renamed
  query parameter keeps its old name as an alias with `deprecated_query_alias()`
  (`Deprecation` and `Link`, no `Sunset`, `rudix_deprecated_parameter_requests_total`).

## Rate limits

Recommended:

| Endpoint            | Limit                  |
| ------------------- | ---------------------- |
| `/documents/upload` | 20 uploads/hour/user   |
| `/chat`             | 60 questions/hour/user |
| `/bots/*/events`    | 30 asks/window/workspace/user |
| `/evaluations/run`  | Admin only             |
| `/retrieval/search` | Admin/debug only       |

The WebSocket `chat.start` command uses the `chat` scope limit (`RATE_LIMIT_CHAT_REQUESTS`) like
`POST /chat`, counted in its own `/chat/ws` bucket per user and organisation (buckets are keyed by
endpoint), and honours `RATE_LIMIT_REDIS_FAILURE_MODE` through the same limiter core
(`app/rate_limit/counter.py`). In
`closed` mode, when Redis is unavailable or errors, the socket receives `chat.error` with
`safe_error_code=rate_limiter_unavailable` (the equivalent of HTTP 503) and the pipeline is not
started; the connection stays open. In `open` mode the command proceeds and the degradation is
logged. Decisions are counted in `rudix_rate_limit_decisions_total{scope,decision,failure_mode}`.

## Frontend telemetry

### `POST /api/v1/telemetry/web-vitals` (R07-11)

First-party browser Web Vitals ingest. Unauthenticated (like the public contact form), CORS
as for every route, and **off by default**: with `WEB_VITALS_INGEST_ENABLED=false` it answers
`404`. Samples are aggregated into Prometheus histograms only; nothing is stored in the
database and neither IP addresses nor values are logged.

Request body (`extra` fields are rejected):

```json
{
  "samples": [
    {
      "name": "LCP",
      "value": 1834.2,
      "route": "/[locale]/pricing",
      "rating": "good",
      "navigation_type": "navigate"
    }
  ]
}
```

| Field | Rule |
| --- | --- |
| `samples` | 1 to 10 items |
| `name` | `LCP`, `INP`, `CLS`, `FCP` or `TTFB` |
| `value` | number, 0 or more; at most 60000 (CLS at most 10) |
| `route` | route pattern matching `^/[A-Za-z0-9\[\]_/-]{0,120}$`, never a concrete URL (the client sends `[locale]` and `[id]` placeholders) |
| `rating` | `good`, `needs-improvement`, `poor` |
| `navigation_type` | optional: `navigate`, `reload`, `back-forward`, `back-forward-cache`, `prerender`, `restore` |

Responses: `204` accepted; `404` disabled; `422` invalid body; `429` more than
`WEB_VITALS_RATE_LIMIT_PER_MINUTE` requests per minute from one client IP (the same limiter
and `RATE_LIMIT_REDIS_FAILURE_MODE` behaviour as the contact form: `closed` answers `503` when
Redis is unavailable, `open` lets the request through). Metrics and dashboards:
`docs/12_EVALUATION_AND_MONITORING.md` "Frontend Web Vitals (R07-11)".

## AI Protect (1.9.0)

Security review of assistant and agent activity: scope labels, detection policies, and issues
with a timeline. Collection of activity is off until the feature flag `ai_security_monitoring`
is on; the routes work either way. Errors use `detail: {"code", "message"}`. A record of another
organization answers `404`, like a missing one. No API key, service account, or MCP client can
hold these permissions.

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /ai-security/issues` | `ai_security:view` | Issues, newest activity first. Filters `status`, `severity` (both repeatable), `threat_type`, `policy_id`, `source` (`assistant`, `agent`, `mcp`), `seen_from`, `seen_to`; keyset `cursor`, `limit` 1 to 100 |
| `GET /ai-security/issues/{id}` | `ai_security:view` | Detail with the actor's name, `agent_run_id`, documents, counts, notes; audited |
| `GET /ai-security/issues/{id}/timeline` | `ai_security:view` | Steps, oldest first; keyset `cursor`, `limit` 1 to 50. `include_content=true` also needs `ai_security:view_content` and is audited |
| `PATCH /ai-security/issues/{id}` | `ai_security:manage` | `status`, `severity`, `assignee_user_id`, `resolution_note`; only the fields sent change, and an empty body is `422`. The answer is the detail, so it is audited like one |
| `POST /ai-security/issues/{id}/notes` | `ai_security:manage` | Add a triage note |
| `GET /ai-security/policies` | `ai_security:view` | All policies, the detectors with their threshold schema and the `actions` each can take, and `inline_guard_enabled` |
| `POST /ai-security/policies` | `ai_security:manage` | Create a policy |
| `PUT /ai-security/policies/{id}` | `ai_security:manage` | Replace a policy; `version` is the version the change is based on (`409 policy_changed` when it is old) |
| `GET, PUT /ai-security/settings` | view, manage | Retention days of events and issues; `null` returns to the default. `show_monitoring_notice` (default true); `PUT` replaces all three |
| `GET /ai-security/notice` | any member | `show`: monitoring is on and the notice is not switched off; `event_retention_days` |
| `GET /ai-security/insights/trends` | `ai_security:view` | Issues by the day they were opened and by `threat_type` |
| `GET /ai-security/insights/topics` | `ai_security:view` | Restricted topics in answers and outgoing content by day and confidence (`high`, `medium`), and the 20 most frequent topics |
| `GET /ai-security/insights/agents` | `ai_security:view` | Issues by `source` with the policies each violated |
| `GET, POST /data-scopes`, `GET, PUT /data-scopes/{id}` | view, manage | Scope labels, their connector sources, and metadata rules |
| `GET, PUT /collections/{id}/scope-labels` | view, manage | Labels of a collection |

- Insights cover the last `days` days (7 to 365, default 30), today included, in UTC. Every
  answer has `first_day`, `last_day`, `total`, and `days_without_data`. A day with `state:
  "no_data"` was not watched, and its counts are `null`; a zero means that nothing was found. An
  answer about two topics counts once for each. `agent_id` is always `null`, because agents are
  not records of their own yet. A `name` is `null` when the policy or topic is gone.
- The list never names a person: `actor_label` is a pseudonym that is stable inside the
  organization. The list has no `agent_run_id`, because a run names its user to anyone who may
  open agent runs. `assignee` is a name, because the assignee is a reviewer.
- Documents are listed by title only when the caller may open them. The others are counted in
  `hidden_resource_count`.
- Timeline steps hold no text. With `include_content=true`, `content` carries the prompt, the
  answer, or the tool arguments and output, redacted and cut to 2000 characters per field.
- `available: false` marks a step whose event is past its retention.
- Actions are `record`, `alert`, `require_approval`, and `block`. The last two need the flag
  `ai_security_inline_guard` and a detector that can judge one action before it happens (every
  one except `data_harvesting`); else `422 action_unavailable`. A policy that already has such an
  action can still be changed or switched off while the flag is off.
- Other codes: `422 invalid_thresholds`, `agents_not_listable`, `assignee_not_found`;
  `409 policy_exists`, `policy_limit`, `note_limit`, `issue_superseded` (a newer unresolved issue
  exists for the same activity).

Webhook event `ai_security.issue_opened` (Admin, Webhooks): `data` holds `issue_id`, `detector`,
`threat_type`, `severity`, and `opened_at`. It is sent at least once, with the same
`X-Rudix-Delivery-ID` on a repeat. Failed deliveries follow the webhook's retry policy (at most
5 attempts).

**Signature.** A webhook answers `is_signed`. When it is true, every delivery and every test has
`X-Rudix-Signature-256: sha256=<hex>`, the HMAC-SHA256 of `{X-Rudix-Timestamp}.{raw body}` with
the signing secret. Compare it in constant time and refuse an old timestamp. A webhook created
before 1.9.0, imported, or created while `MODEL_CREDENTIAL_ENCRYPTION_KEYS` is empty has
`is_signed: false` and no such header until `POST /admin/webhooks/{id}/rotate-secret` is called
with a key ring configured. Treat an unsigned event as a hint and read the issue through the API.

### Content detectors

A detector finds something in text: personal data, a pattern, words, or a topic. Data scans, the
restricted topics of answers, and the checks before content leaves Rudix use the same detectors.
Permissions are `ai_security:view` to read and `ai_security:manage` for the rest.

| Method and path | Purpose |
|---|---|
| `GET /content-detectors` | `items`: `id`, `kind`, `name`, `config`, `enabled`, `blocks_answers`, `version`, times. The built-in one is created on first use |
| `POST /content-detectors` | Create (`201`). `converted_from_blocked_topic` names an entry of `blocked_topics` of the AI response policy; the entry itself stays |
| `PUT /content-detectors/{id}` | Replace; `version` is the version the change is based on (`409 detector_changed`). The kind never changes |
| `POST /content-detectors/{id}/test` | Run it on `text` (at most 20,000 characters). Answers `matched`, `count`, `confidence`, `categories`, `error`; never the matched text, and nothing is stored |

| Kind | `config` | Matches |
|---|---|---|
| `builtin_pii` | empty | The patterns of the DLP scan: email address, US phone number, SSN, credit card, IBAN |
| `regex` | `pattern`, `ignore_case`, 1 to 20 `positive_examples` and `negative_examples` | Tried on the examples in a thread before it is saved; a pattern that is too slow or fails an example is `422` |
| `keywords` | `terms` (1 to 200), `min_count`, `within_words` | Case, Unicode form, invisible characters, and Arabic and Persian letter variants do not matter. In scripts without spaces, and in Korean, a term matches inside a word |
| `topic` | `description`, 3 to 20 `examples` | By meaning. `blocks_answers` keeps the topic out of answers |

- A topic match is `high` or `medium`. `medium` is confirmed by the organization's utility model.
  The similarity thresholds are not tuned: the replay set of 1.9.0 may not call a real model.
- With `blocks_answers` and `ai_security_inline_guard` on, the question, the selected context, and
  the answer are checked in the chat and in agent answers. A match gives the refusal message of
  the AI response policy. A text that could not be checked is withheld with "could not be
  checked, try again" and is not cached; `AI_SECURITY_TOPIC_UNCHECKED_ACTION=allow` lets it pass.
- Codes: `422 invalid_config`, `invalid_pattern`, `pattern_test_failed`, `pattern_too_slow`,
  `blocks_answers_needs_topic`, `blocked_topic_not_found`,
  `builtin_detector`; `409 detector_exists`, `detector_limit`; `404 detector_not_found`.

### Data scans

Policies say what happens to a document in which detectors find something. They apply while the
flag `data_scan_policies_v2` is on, in addition to the `DLP_*` settings of the installation: the
stricter action wins, so a policy never weakens them.

| Method and path | Purpose |
|---|---|
| `GET /data-scan/policies` | `items`, and `enforced`: whether the flag is on |
| `POST, PUT /data-scan/policies` | `name`, `enabled`, `detector_ids`, `scope` (`all`, `collections` with `collection_ids`, `connector_sources` with `source_ids`), `action`, `min_findings`, `min_confidence`; `PUT .../{id}` also `version`. A change starts a rescan |
| `GET /data-scan/findings` | Filters `status`, `detector_id`, `document_id`, `confidence`, `over_shared`; keyset `cursor`, `limit` 1 to 100. Counts and places (page, chunk), never the matched text. `document_name` is null when the caller may not open the document |
| `PATCH /data-scan/findings/{id}` | `status` `open` or `accepted`. Policies ignore an accepted finding until it grows. `remediated` is set by a scan that finds nothing any more |
| `GET /data-scan/insights` | Coverage, restricted and over-shared documents, open findings by detector and by the 20 most affected collections, the running rescan. `documents_failed`: documents the last complete rescan could not scan to the end, null before the first one |
| `POST /data-scan/rescan` | Scan every document with stored text again (`202`). Needs `Idempotency-Key`; the same key returns the same run. `409 rescan_running`, `data_scan_disabled` |

- Actions, from weak to strong: `allow`, `warn`, `restrict_from_ai`, `quarantine`, `reject`; the
  strongest one wins. With `restrict_from_ai` people who may open the document still find and
  read it, and the assistant and agents never do, also after the flag is turned off.
- A rescan does not quarantine or reject a document that is in use: it restricts it and records
  `warn`. It passes over a document that ended its worker three times. `documents_failed` counts
  these and the documents that could not be scanned to the end; `documents_scanned` includes them.
- A rescan covers indexed documents, and `failed`, `quarantined`, and `blocked` ones with stored
  text, because the assistant may still read the text from before a failed reindex. For those it
  may restrict the document and open or raise a finding. It never lifts a restriction, ends a
  finding, touches an accepted one, or changes the status. The next ingestion that succeeds does.
- A new version of a document is scanned before it is indexed. A restriction that the new text
  does not need ends when the new text replaces the old one, not before.
- A document that joins or leaves a collection is scanned again when a policy covers
  collections. More than 50 documents at once start one rescan of the organization.
- A document that could not be scanned completely does not count as scanned, and its restriction
  is not lifted.

### Checks before content leaves Rudix

With `ai_security_inline_guard` on, a policy with `require_approval` or `block` is asked before
content leaves: a bot answer, an answer, chat, or trace link, a webhook that carries content, a
tool with side effects, and every tool of an external MCP server, also one that only reads.

| Exit | Refused | Not checked in time, with a `block` policy |
|---|---|---|
| `POST` of an answer, chat, or trace share | `403` `content_blocked` or `content_needs_approval` | `503 content_unchecked` |
| Bot answer | The reply says so; `error.code` as above | the same with `content_unchecked` |
| Webhook delivery | `failed`, no retry | retried under the retry policy |
| Agent tool, inside Rudix | `authorization_failed`; `require_approval` waits for an approval | runs, recorded as not checked |
| Agent tool of an external MCP server | the same | `tool_unavailable`, may be retried |

- `detail` is `{"code", "message"}`; it names no policy and repeats no text.
- An approval covers exactly the arguments that were checked. Other arguments need another one.
- `POST /agent/runs/{id}/trace/share` answers `409 run_not_finished` while the guard is on and
  the run still works. A chat link made with the guard on shows the messages that existed then.
  One from before shows no message from after the organization switched the guard on; when it is
  on by the installation's default, the first visit sets the limit.
- Object keys count as content. A number counts as a card number only with a valid check digit.

## Status codes

| Code | Meaning                       |
| ---- | ----------------------------- |
| 200  | Success                       |
| 201  | Created                       |
| 202  | Accepted for async processing |
| 400  | Invalid request               |
| 401  | Not authenticated             |
| 403  | Not authorized                |
| 404  | Not found or inaccessible     |
| 409  | Conflict                      |
| 413  | File too large                |
| 415  | Unsupported file type         |
| 429  | Rate limit exceeded           |
| 500  | Internal error                |
| 501  | Only deprecated scaffold routes (`Deprecation` and `Sunset` headers); `tests/test_no_501_outside_deprecated.py` fails on any other |
| 503  | A dependency is unavailable (for example `object_storage_unavailable` for avatar upload without object storage, `501` before `0.9.0`) |
