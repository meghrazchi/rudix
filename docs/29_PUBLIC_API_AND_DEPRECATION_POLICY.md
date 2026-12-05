# 29. Public API and Deprecation Policy

Status: implemented in `0.9.0` (R09-07).

This guide is for developers who integrate with Rudix from their own code: upload documents,
ask grounded questions, and read the citations. It covers authentication, a quickstart,
pagination, rate limits, errors, and what `/api/v1` promises across releases.

The machine-readable contract is **`docs/api/openapi.public.json`** (OpenAPI 3.1). It is
generated from the running code, never edited by hand, and lists only the public operations.
TypeScript types generated from it live in `sdk/typescript/` (see [SDK](#sdk)).

## What is public

Every route has an audience in `backend/app/api/openapi_surface.py`:

| Audience | Meaning | In the public document |
|---|---|---|
| `public` | For integrators; covered by the versioning policy below | Yes |
| `internal` | Used by the Rudix web app, bots, inbound webhooks, SCIM, or operators; may change without notice | No |
| `admin` | Organisation administration under `/api/v1/admin` | No |

The public set (21 operations, unchanged since `0.9.0`):

- Health and status: `GET /api/v1/health`, `GET /api/v1/ready`, `GET /api/v1/status`.
- Documents: `POST /api/v1/documents/upload`, `GET /api/v1/documents`,
  `GET /api/v1/documents/{document_id}`, `GET /api/v1/documents/{document_id}/status`,
  `DELETE /api/v1/documents/{document_id}`.
- Collections: `GET /api/v1/collections`, `POST /api/v1/collections`,
  `GET /api/v1/collections/{collection_id}`, `PATCH /api/v1/collections/{collection_id}`,
  `DELETE /api/v1/collections/{collection_id}`,
  `GET /api/v1/collections/{collection_id}/documents`,
  `POST /api/v1/collections/{collection_id}/documents`,
  `DELETE /api/v1/collections/{collection_id}/documents/{document_id}`.
- Chat: `POST /api/v1/chat`, `POST /api/v1/chat/sessions`, `GET /api/v1/chat/sessions`,
  `GET /api/v1/chat/sessions/{session_id}`, `GET /api/v1/chat/sessions/{session_id}/messages`.

Login, refresh and session cookies, telemetry, metrics, WebSocket tickets, search and debug
routes, SCIM, inbound webhooks, bot events, and billing webhooks are internal. A route that
nobody classified fails `backend/tests/test_openapi_surface.py`, so the public set only grows
by decision.

## Authentication

Send a bearer token in the `Authorization` header:

```http
Authorization: Bearer rudix_...
```

Two kinds of credential work with the public API. Both belong to exactly one organisation,
so you never send an organisation header with them.

- **API keys** (`rudix_...`). An organisation owner, admin, or developer creates one in the web
  app under *Admin -> API keys* (`/admin/api-keys`) and picks its scopes. The key is shown once; store it as a secret.
  Keys can be rotated and revoked there; a revoked or expired key answers `401`.
- **Service-account tokens** (`svc_...`). For non-human integrations that should not be tied
  to a person: an admin creates a service account under *Admin -> Service accounts* and issues
  tokens for it (`/admin/service-accounts`) with the same scopes. A service account can
  **read** documents and their status (`GET /documents`, `GET /documents/{document_id}`,
  `GET /documents/{document_id}/status`) and, since `1.0.0`, collections and their documents.
  Upload, delete, collection changes, and every chat operation record the user who acted,
  and a service account is not a user, so those answer `403` with the code
  `CREDENTIAL_NOT_LINKED_TO_USER`; use an API key for them. The same applies to an API key
  whose creator's account was deleted.

An API key acts for the member who created it: documents it uploads name that member as the
uploader, and its chat sessions are that member's sessions (they also appear in the member's
web app, and `GET /chat/sessions` with the key lists the member's other sessions too). Create
keys from a dedicated integration account when that matters.

Scopes:

| Scope | Grants |
|---|---|
| `documents:read` | List and read documents and their status |
| `documents:write` | `documents:read`, plus upload and delete |
| `collections:read` | List and read collections and their documents (since `1.0.0`) |
| `collections:write` | `collections:read`, plus create, update, delete, and add or remove documents (since `1.0.0`) |
| `chat:write` | Ask questions (`POST /chat`), create and list chat sessions and messages |
| `evaluations:run` | Evaluation runs (not part of the public set) |
| `evaluations:manage` | CI evaluation bootstrap: evaluation sets, questions, and gate create (not part of the public set; opt-in, CI only) |
| `webhooks:manage` | Webhook management (not part of the public set) |

A credential without the needed scope answers `403` with the message
`API key does not have the required scopes`.

A key acts for its creator but without the creator's organisation role, so collection access
policies apply to it as to a member: an `admin_only` collection, or one shared with roles
only, is not visible to it. A signed-in user's access token
(`Authorization: Bearer <access token>` with `X-Organization-ID: <organisation id>`) also
works on every public operation; the `X-Organization-ID` header is only for user access
tokens, and API keys and service-account tokens ignore it.

## Quickstart

1. Create an API key with the scopes `documents:write` and `chat:write` (Admin -> API keys)
   and export it:

   ```bash
   export RUDIX_URL="https://rudix.example.com"
   export RUDIX_API_KEY="rudix_..."
   ```

2. Upload a PDF, TXT, or DOCX file:

   ```bash
   curl -sS -X POST "$RUDIX_URL/api/v1/documents/upload" \
     -H "Authorization: Bearer $RUDIX_API_KEY" \
     -F "file=@employee-handbook.pdf"
   ```

   The answer is `201` with `document_id`, `status: "uploaded"`, and `queue_status`.

3. Poll the status until it is `indexed` (or `failed`):

   ```bash
   curl -sS "$RUDIX_URL/api/v1/documents/$DOCUMENT_ID/status" \
     -H "Authorization: Bearer $RUDIX_API_KEY"
   ```

   Indexing runs in the background; poll every few seconds and back off. `failed` comes with
   a safe `error_message` and `error_details`.

4. Ask a question:

   ```bash
   curl -sS -X POST "$RUDIX_URL/api/v1/chat" \
     -H "Authorization: Bearer $RUDIX_API_KEY" \
     -H "Content-Type: application/json" \
     -d '{"question": "How many days of annual leave do employees get?"}'
   ```

5. Read the citations. The answer carries `answer`, `confidence_score`,
   `confidence_category`, `not_found`, and `citations`; each citation names `document_id`,
   `chunk_id`, `filename`, `page_number`, and a short `text_snippet`. When the documents do
   not support an answer, `not_found` is `true` and the answer says so instead of guessing.
   Pass `chat_session_id` from the answer to continue the same conversation, and list
   conversations with `GET /api/v1/chat/sessions`.

`backend/tests/test_public_api_quickstart.py` runs these steps against the app on every
change.

## Pagination

List operations take `limit` and either `offset` or `cursor` (R04-04):

- **Offset**: `?limit=20&offset=40`. The response carries `total`.
- **Cursor**: start without `cursor`; when the response has `next_cursor`, pass it back as
  `?cursor=...` for the next page. With a cursor, `total` is `null` unless you add
  `include_total=true`. Documents support a cursor only with `sort_by=created_at`
  (otherwise `400 CURSOR_SORT_UNSUPPORTED`). A malformed cursor answers `400 INVALID_CURSOR`.

Cursors are opaque; do not build or parse them. Every list echoes `limit` and `offset`
(the collection lists since `1.0.0`). Lists that search take `search`.

## Rate limits

Requests are limited per user and per organisation, by scope (upload, chat, and others). A limited request answers `429`
with the code `rate_limit_exceeded` and these headers:

| Header | Meaning |
|---|---|
| `Retry-After` | Seconds to wait before retrying |
| `X-RateLimit-Limit` | The limit for this window |
| `X-RateLimit-Remaining` | Requests left in the window |
| `X-RateLimit-Reset` | When the window resets (Unix seconds) |
| `X-RateLimit-Scope` | Which limit applied (`user` or `organization`), when known |

Wait at least `Retry-After` seconds, then retry with backoff. When the limiter itself is
unavailable and the deployment is configured to fail closed, the answer is `503` with the code
`rate_limiter_unavailable`. Plan quotas (questions, uploads, tokens) answer `403` with the
code `plan_limit_exceeded`.

## Errors

Every error uses one envelope:

```json
{
  "error": {
    "code": "DOCUMENT_NOT_FOUND",
    "message": "Document not found",
    "request_id": "6c1f0e9a-...",
    "details": null
  },
  "detail": "Document not found"
}
```

`code` is stable: codes are added, never renamed (R04-10). `request_id` is also sent as the
`X-Request-ID` header; quote it when you report a problem. `details` carries structured
information (for example the field errors of a `422`), or `null`. `detail` is a legacy alias
of the original detail. It is deprecated (`deprecated: true` on `ErrorEnvelope.detail`) but kept
for all of `/api/v1`; it is removed only in `/api/v2`. Read `error` in new code.

Messages never contain stack traces, secrets, provider internals, or document text.

Codes by HTTP status when nothing more specific applies:

| Code | Status |
|---|---|
| `BAD_REQUEST` | 400 |
| `UNAUTHENTICATED` | 401 |
| `FORBIDDEN` | 403 |
| `NOT_FOUND` | 404 |
| `CONFLICT` | 409 |
| `PAYLOAD_TOO_LARGE` | 413 |
| `VALIDATION_ERROR` | 422 |
| `RATE_LIMITED` | 429 |
| `INTERNAL_ERROR` | 500 |
| `NOT_IMPLEMENTED` | 501 (deprecated scaffolds only) |
| `SERVICE_UNAVAILABLE` | 503 |

Specific codes (`backend/app/core/error_codes.py`):

| Code | When |
|---|---|
| `AI_RESPONSE_POLICY_NOT_FOUND` | AI response policy not found |
| `API_KEY_NOT_FOUND` | API key not found |
| `AGENT_APPROVAL_NOT_FOUND` | Agent approval not found |
| `AGENT_RUN_NOT_FOUND` | Agent run not found |
| `CHAT_SESSION_NOT_FOUND` | Chat session not found |
| `CHUNKING_PROFILE_NOT_FOUND` | Chunking profile not found |
| `COLLECTION_NOT_FOUND` | Collection not found |
| `CONFLICT_NOT_FOUND` | Conflict not found |
| `CURSOR_SORT_UNSUPPORTED` | Cursor pagination requires `sort_by=created_at` |
| `DOCUMENT_NOT_FOUND` | Document not found |
| `DOMAIN_VERIFICATION_NOT_FOUND` | Domain verification not found |
| `EVALUATION_QUESTION_NOT_FOUND` | Evaluation question not found |
| `EVALUATION_RUN_NOT_FOUND` | Evaluation run not found |
| `EVALUATION_SET_NOT_FOUND` | Evaluation set not found |
| `EXPERIMENT_NOT_FOUND` | Experiment not found |
| `FEEDBACK_NOT_FOUND` | Feedback not found |
| `GATE_RUN_NOT_FOUND` | Gate run not found |
| `INCIDENT_NOT_FOUND` | Incident not found |
| `INSTALLATION_NOT_FOUND` | Installation not found |
| `INVALID_DOCUMENT_ID_FORMAT` | A document id is not a UUID |
| `INVALID_ORGANIZATION_CONTEXT` | Invalid organisation context |
| `INVALID_CURSOR` | Malformed pagination cursor |
| `INVALID_PRINCIPAL_CONTEXT` | Invalid principal context |
| `INVALID_USER_CONTEXT` | Invalid user context |
| `INVITATION_NOT_FOUND` | Invitation not found |
| `JOB_NOT_FOUND` | Job not found |
| `MEMBER_NOT_FOUND` | Member not found |
| `MESSAGE_NOT_FOUND` | Message not found |
| `METADATA_FIELD_NOT_FOUND` | Metadata field not found |
| `NO_ACTIVE_ORGANIZATION_CONTEXT` | No active organisation context |
| `NO_ACTIVE_ORGANIZATION_CONTEXT_FOR_PRINCIPAL` | No active organisation context for the caller |
| `ORGANIZATION_NOT_FOUND` | Organisation not found |
| `PIPELINE_RUN_NOT_FOUND` | Pipeline run not found |
| `PRINCIPAL_IDENTITY_CONTEXT_IS_INVALID` | Caller identity is invalid |
| `PRINCIPAL_ORGANIZATION_CONTEXT_IS_INVALID` | Caller organisation is invalid |
| `PRINCIPAL_USER_CONTEXT_IS_INVALID` | Caller user is invalid |
| `QUALITY_GATE_NOT_FOUND` | Quality gate not found |
| `RAG_PROFILE_NOT_FOUND` | RAG profile not found |
| `REVIEW_ITEM_NOT_FOUND` | Review item not found |
| `ROLE_NOT_FOUND` | Role not found |
| `SAFETY_EVAL_RUN_NOT_FOUND` | Safety evaluation run not found |
| `SERVICE_ACCOUNT_NOT_FOUND` | Service account not found |
| `SHARE_LINK_NOT_FOUND_EXPIRED_OR_REVOKED` | Share link not found, expired, or revoked |
| `SHARE_NOT_FOUND` | Share not found |
| `VARIANT_NOT_FOUND` | Variant not found |
| `VERIFIED_ANSWER_NOT_FOUND` | Verified answer not found |
| `WEBHOOK_NOT_FOUND` | Webhook not found |
| `WORKFLOW_NOT_FOUND` | Workflow not found |
| `CREDENTIAL_NOT_LINKED_TO_USER` | `403`, a service-account token (or an API key whose creator is gone) on upload, delete, collection changes, or chat |
| `FROM_MUST_BE_LESS_THAN_OR_EQUAL_TO_TO` | A `from` date is after the `to` date |
| `PROFILE_ID_MUST_BE_A_VALID_UUID` | `profile_id` is not a UUID |
| `SHARE_LINK_PASSWORD_REQUIRED` | A share link needs its password |
| `SHARE_LINK_USER_NOT_ALLOWED` | The caller is not allowed on a share link |
| `SHARE_ALLOWED_USER_IDS_REQUIRED` | `allowed_user_ids` is empty for `specific_users` |
| `CHAT_SHARE_LIMIT_REACHED` | Ten active share links per session |
| `ANSWER_SHARE_LIMIT_REACHED` | Ten active share links per answer |
| `NO_RELEVANT_ANSWER_FOUND` | No relevant answer found |
| `NO_INDEXED_FILES_FOUND` | No indexed files in scope |
| `REQUEST_COULD_NOT_BE_PROCESSED` | The request could not be processed |
| `CHAT_MESSAGE_CREATE_NOT_IMPLEMENTED` | The deprecated session-message scaffold |

Structured lower-case codes:

| Code | When |
|---|---|
| `rate_limit_exceeded` | `429`, see [Rate limits](#rate-limits) |
| `rate_limiter_unavailable` | `503`, the rate limiter is unavailable |
| `plan_limit_exceeded` | `403`, a plan quota is used up |
| `object_storage_unavailable` | `503`, avatar upload without object storage (was `501` before `0.9.0`) |
| `csrf_origin_rejected` | `403`, cookie refresh or logout from a foreign origin (web app only) |
| `realtime_unavailable` | `503`, realtime event stream without Redis (web app only) |
| `realtime_connection_limit` | `429`, too many open event streams (web app only) |

Chat routes also return structured codes such as `document_not_found` and
`chat_session_not_found` inside `error.code`; treat any unknown code by its HTTP status.

## Versioning and deprecation

What `/api/v1` guarantees for public operations:

- **Additive changes only.** New operations, new optional request fields, new response
  fields, new enum values in responses, and new error codes can appear in any release. Your
  client must ignore fields it does not know.
- **No removal or rename without deprecation.** A deprecated field or operation keeps working
  for at least one minor release after the deprecation is announced, and nothing public is
  removed before its `Sunset` date.
- **Announcement.** Every deprecation is listed in `docs/CHANGELOG.md` and marked in the
  public document (`deprecated: true`, `x-deprecated-since`, `x-sunset`).
- **Headers.** A deprecated operation answers with:
  - `Deprecation: @<unix seconds>` (RFC 9745): when it was deprecated;
  - `Sunset: <HTTP date>` (RFC 8594): the earliest removal date, at least 90 days after the
    announcement;
  - `Link: <notes>; rel="deprecation"`: where the migration notes are.
- **Measurement.** Operators see the use of deprecated routes in
  `rudix_deprecated_route_requests_total{route}` and of deprecated parameters in
  `rudix_deprecated_parameter_requests_total{route,parameter}` before removing anything.
- Breaking changes go to a new prefix (`/api/v2`), with `/api/v1` kept for the transition.

Internal and admin routes carry no such promise, although the same headers are used when they
are deprecated.

### Deprecated routes

| Route | Deprecated since | Sunset | Replacement |
|---|---|---|---|
| `POST /api/v1/documents/upload-url` | 2026-11-28 (`0.9.0`) | 2027-03-01 (removal `1.1.0`) | `POST /api/v1/documents/upload` |
| `POST /api/v1/chat/sessions/{session_id}/messages` | 2026-11-28 (`0.9.0`) | 2027-03-01 (removal `1.1.0`) | `POST /api/v1/chat` with `chat_session_id` |

Both are scaffolds that answer `501`; they keep answering `501` until they are removed. No
other route answers `501` (`backend/tests/test_no_501_outside_deprecated.py`).

### Deprecated parameters

A deprecated query parameter is an alias of its canonical name: it keeps working, is marked
`deprecated: true` in the public document, and a request that uses it answers with
`Deprecation: @<unix seconds>` and `Link: <...#deprecated-parameters>; rel="deprecation"`.
There is no `Sunset`: these aliases are removed only in `/api/v2`. Sending the alias and the
canonical name with different values answers `422 VALIDATION_ERROR` with an `error.details`
item of type `conflicting_parameters`.

| Route | Old name | Canonical name | Deprecated since | Removal |
|---|---|---|---|---|
| `GET /api/v1/documents` | `filename_query` | `search` | `1.0.0` | `/api/v2` |
| `GET /api/v1/collections` | `name_query` | `search` | `1.0.0` | `/api/v2` |

### Removed and kept in 1.0.0

A deprecated item is removed only when it was announced in an earlier release, at least one
release has passed, the frontend, SDK, bots, MCP adapter, and tests no longer use it, and a
replacement exists. Everything else is kept with a removal version.

| Item | Deprecated since | Decision | Replacement | Removal version | Why |
|---|---|---|---|---|---|
| `?token=` on `/chat/ws` (and `CHAT_WS_ALLOW_QUERY_TOKEN`) | `0.2.0` (off by default `0.5.0`) | Removed | `?ticket=` from `POST /chat/ws-ticket`; `Authorization` header | `1.0.0` | All four conditions hold: the frontend is ticket-only since `0.5.0`, no SDK, bot, MCP or load client opens the socket with a token. A `?token=` handshake closes with `4401` (`query_token_removed`) and is still counted in `rudix_chat_ws_auth_total{method="query_token"}`; a set variable logs `settings.removed_setting_present` |
| `CHAT_PIPELINE_V2` | `0.5.0` | Removed | None needed (the staged pipeline always runs) | `1.0.0` | No effect since `0.5.0`, no organisation override; a set value logs `settings.removed_setting_present` |
| `POST /api/v1/documents/upload-url`, `POST /api/v1/chat/sessions/{session_id}/messages` (`501` scaffolds) | `0.9.0` | Kept | `POST /api/v1/documents/upload`; `POST /api/v1/chat` with `chat_session_id` | `1.1.0` | `0.9.0` published `Sunset: 2027-03-01`, the earliest removal date; their unused frontend clients were removed in `1.0.0` |
| `detail` error alias | `0.4.0` (envelope) | Kept, marked `deprecated` | `error.code`, `error.message`, `error.details` | `/api/v2` only | The frontend normaliser falls back to it and many backend tests read it; after the 1.0 freeze its removal is breaking |
| `NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ` | `0.7.0` | Kept | Refresh cookie session | `1.1.0` | Playwright specs seed `rudix.session.v1`, and no release was deployed, so users have had no transition |
| `FEATURE_ENABLE_LLM`, `FEATURE_ENABLE_EMBEDDINGS`, `FEATURE_ENABLE_TABLE_AWARE_RETRIEVAL`, `FEATURE_ENABLE_OCR_QUALITY_DOWNRANKING`, `FEATURE_ENABLE_PARENT_CONTEXT_EXPANSION`, `FEATURE_ENABLE_PRODUCT_ANALYTICS`, `FEATURE_ENABLE_QUERY_ANALYTICS` | `0.9.0` | Kept | Always on | `1.1.0` | Not one release old (none has an organisation override) |
| `SSO_CALLBACK_TOKEN_IN_URL` | `0.9.0` | Kept | Refresh cookie on `/sso/callback` | `1.1.0` | Not one release old |
| `NEXT_PUBLIC_SENTRY_CLIENT=legacy` | `0.9.0` | Kept | `sdk` (default) | `1.1.0` | Not one release old |

## The 1.0 contract

Release `1.0.0` freezes the public API (R10-01). The baseline is
**`docs/api/contract/openapi.public.v1.json`**, a snapshot of the public document. Internal
and admin routes are not part of it and keep "may change without notice".

`backend/scripts/check_api_compat.py` compares the live public export with the baseline.
Only additive changes pass. A change is **breaking** (the check fails) when, compared with
the baseline:

- a path or an operation is removed, or an operation's `operationId` changes (the SDK types
  key on it);
- a path, query, or header parameter is removed, becomes required, or a new required one is
  added; its type or format changes; an enum value is removed, a free value becomes an enum,
  or a length, range, or pattern limit gets stricter;
- a request body is added as required or becomes required, or a request media type is no
  longer accepted;
- a request property is removed, becomes required, or a new required one is added; its type
  or format changes in a way that accepts fewer values; an enum value is removed; a limit
  gets stricter; or it stops accepting `null`;
- a success (`2xx`) status or a response media type is removed;
- a response property is removed or is no longer required; its type or format changes; or it
  can now be `null`;
- an operation (or the global default) needs a security scheme or scope that a client which
  worked before does not have.

Reported but never a failure: new paths, operations, optional parameters and properties,
optional request bodies, new response statuses, new enum values (request and response),
widened request types, and anything newly marked deprecated. `info`, `servers`, `tags`,
examples, and descriptions are ignored. `$ref`, `allOf`, nested objects and arrays, and
`anyOf`/`oneOf` with a `null` branch (nullable) are followed. Every rule has a stable id
(`path_removed`, `response_became_nullable`, ...) printed with a JSON pointer to the place;
the full list is `BREAKING_RULES` in `backend/app/api/contract_compat.py`.

Run it from `backend/`:

```bash
.venv/bin/python scripts/check_api_compat.py                 # exit 0 ok, 1 breaking, 2 usage or I/O error
.venv/bin/python scripts/check_api_compat.py --format json   # machine-readable findings
.venv/bin/python scripts/check_api_compat.py --baseline OLD.json --current NEW.json
```

CI runs it as `API breaking-change check`; `make test` runs it through
`backend/tests/test_api_contract_snapshot.py`. A breaking finding is never waived: redesign
the change additively (for example, add the new name and keep the old one as a deprecated
alias). A change that cannot be made additively needs `/api/v2`.

Only the release integrator refreshes the baseline, once after the last merge of a release,
with `--write-baseline`. It rewrites the file with the live export and refuses (exit 1) while
any breaking finding remains, so the baseline only ever grows.

## SDK

`sdk/typescript/` holds `@rudix/api-types`: TypeScript types generated from
`docs/api/openapi.public.json` with `openapi-typescript` (`src/schema.d.ts`). It has no
runtime code; use it with `fetch` or any HTTP client (`sdk/typescript/README.md` has an
example). The package version follows the backend version. Publishing it to a registry is an
operator step; the repository has no publish job.

## Where things live

| What | Where |
|---|---|
| Public document | `docs/api/openapi.public.json` |
| Regenerate it | `cd backend && .venv/bin/python scripts/export_openapi.py --public ../docs/api/openapi.public.json` |
| Check it (CI) | `cd backend && .venv/bin/python scripts/export_openapi.py --public --check ../docs/api/openapi.public.json` |
| 1.0 contract baseline | `docs/api/contract/openapi.public.v1.json` |
| Check for breaking changes (CI) | `cd backend && .venv/bin/python scripts/check_api_compat.py` |
| Refresh the baseline (release integrator) | `cd backend && .venv/bin/python scripts/check_api_compat.py --write-baseline` |
| Audience registry | `backend/app/api/openapi_surface.py` |
| Route index (every route, audience, deprecated) | `docs/api/ROUTE_INDEX.md`, generated by `cd backend && .venv/bin/python scripts/export_route_index.py` (`--check` in CI) |
| Public document builder | `backend/app/api/openapi_public.py` |
| Deprecation helper | `backend/app/core/deprecation.py` |
| SDK types | `sdk/typescript/src/schema.d.ts` (`node frontend/scripts/generate-sdk-types.mjs`) |
| Full internal schema (web app) | `frontend/openapi.json` |
