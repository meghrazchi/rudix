# Building a Connector

How to add a source (chat, tickets, records, files) to Rudix. A connector is one self-contained
backend package; the sync engine, ingestion, chat, and graph need no provider branches.

## 1. Files

| File in `backend/app/domains/connectors/providers/<name>/` | Holds |
|---|---|
| `registration.py` | `REGISTRATION`: key, name, scopes, config schema, limits. No I/O, no adapter import |
| `plugin.py` | `PROVIDER_KEY` and `ADAPTER` |
| `client.py` | HTTP calls: paging, error mapping, timeouts |
| `normalizer.py` | Pure functions: provider JSON to `NormalizedExternalItem` and text |
| `access.py` | Pure functions: provider permissions to `ItemAccess` |
| `adapter.py` | The `ConnectorProviderAdapter`, thin |

`provider_discovery.py` finds the package. No shared file has to change.

### Settings: ask for as little as possible

A user connects, signs in, picks from a list, and is done. So:

- Set `source_field` to the one setting `discover_sources` offers choices for (channels,
  repositories, folders). Leave it out when the connector can sync everything the sign-in shows.
- `source_optional` lets older connections go on without that choice. Set it only when an existing
  connector gets a `source_field` later; new connections still have to choose: their first sign-in is
  marked, and no sync starts without a choice.
- An address the customer has to type is allowed only when the sign-in needs it
  (`oauth.endpoint_params`).
- Every other setting needs a `default` and appears under "Advanced".
- Every setting has a `title`, in plain words.
- Set `app_console_url` to the page where an operator registers the app. The setup guide in the UI
  is built from it and from `default_scopes`; no frontend change is needed.

### Sign-in variants

`ProviderOAuthConfig` covers a proof key (`use_pkce`), commas between scopes (`scope_separator`),
a code exchange that repeats scope or state (`exchange_sends`), a refresh without scopes
(`refresh_sends_scope`), token requests as JSON (`token_request_format`, only when the provider
documents it) or with extra headers (`token_request_headers`), and several ways to give a token back (`revoke_style`). Do not add a client
of your own for these.

### Key instead of OAuth

For a provider without OAuth, leave out `oauth` and declare `sign_in=ProviderKeySignIn(...)`; the
setup page and both routes are built from it. `amazon_s3` is the example.

- `api_token` has the one field `api_token`. `service_account` has any fields, which the adapter gets
  together as `service_account_json`.
- Each field has a `title`, `help`, `secret`, `max_length`, and a `pattern` that Python and JavaScript
  read the same way. Mark every value that opens something as `secret`.
- A source anyone can read without a key (`web_pages`) sets `needs_secret=False` and has no secret field.
- `settings` names optional settings the first check needs, because they limit what the key may read.
- `instruction` is one or two sentences; `policy` is the least-privilege policy to copy.
- The key is tried with `discover_sources` when there is a `source_field`, otherwise with one
  `list_items` call. Error texts of the adapter are shown to the admin and must not hold the key.
- Texts in the six languages: `connectors.setup.fields.<key>` and `connectors.setup.providers.<key>`.
- When the key itself says when it ends (a signed link, for example), return that from
  `key_expires_at`; owners and admins then get a notice `CONNECTOR_KEY_EXPIRY_NOTICE_DAYS` before.
- The simulated service gives its key in `key_fields`.

### Memory

One adapter object serves all organizations. Keep nothing on it, on its helpers, or in a module,
except in a `ScopedMemory` (`sdk/memory.py`), which separates connections and forgets. Never use a
token, a workspace id, or an item id alone as a key. A run can go on in another worker that still
remembers the run before: compare the version of a text and the beginning of the run.

## 2. What the adapter gets and returns

- `decrypted_credential` holds the token (`access_token`), the connection's config values (as
  named in `config_schema`), and values kept from sign-in (`token_metadata_fields`).
- `list_items` is the full pass. `delta_sync` returns changes since the cursor. A run without a
  stored cursor is a full pass; items it does not see are removed, so an incomplete full pass
  must raise instead of ending early.
- When the full listing is a search or another list the provider does not call complete, set
  `listing_may_omit = True` and write `find_gone`: it reads the missing items by id and names those
  that are really gone.
- After a full pass the next cursor is the cursor of its **last page request**. Put what the
  first delta needs in every full cursor (for example `started_at`), and make the delta accept
  it. When a full pass has one page its cursor is empty and the next run is a full pass again;
  return a page with `has_more=True` first when that must be avoided.
- When a change list has expired or is incomplete, return `DeltaPage(full_pass_needed=True)`: the
  next run reads everything. Full passes also run every `CONNECTOR_SYNC_FULL_PASS_DAYS` days.
- The engine holds back mass deletions of a full pass, but believes a delta. A delta that compares
  what was known with what is listed now asks `is_too_much_missing` (`sdk/deletions.py`) first,
  and returns `full_pass_needed` instead of those deletions.
- Pages without items end a run after `CONNECTOR_SYNC_MAX_IDLE_PAGES`. Go on inside the page until
  there is an item or about ten calls were made, so that many quiet projects are no problem.
- `content_hash` covers only text that is embedded. A status, access, or reaction change must
  not change it unless that text is in the document.
- Is the id not enough to read an item again, for example because it holds a digest instead of a
  path? Set `download_needs_metadata = True` and take `metadata: dict[str, Any] | None = None` in
  `download_file_content`: the engine passes the metadata of the listed or stored item, also after
  a restart. Do not list the source again to find one item.
- `download_file_content` returns the text of a page, issue, thread, or record as
  `text/plain`, built with `sdk.transcript.render_document`. The same content must give the
  same bytes.
- Item types with text: `wiki_page`, `issue`, `thread`, `record`, `cloud_file`, `attachment`.
  Comments belong in their parent's text, not in items of their own.

## 3. Access

Every item carries `access` (`schemas/access.py`): `public()`, `restricted(readers)`, or
`unknown()`. In doubt return `unknown()`: it is closed. Never return `public()` because a call
failed or a field was missing. Send groups by id and return their people from
`fetch_group_members`. Give an `email` only when the provider verified it.
When its documentation does not say so, write that on the page of the connector: an address opens
documents only to the Rudix member it belongs to.

When the provider does not report a changed permission as a change of the item, set
`rechecks_access = True` and implement `fetch_item_access`: who can read the given stored items now.
Each incremental sync asks it about `CONNECTOR_ACCESS_CHECKS_PER_RUN` items, longest unchecked first.
Return `unknown()` for a hidden, deleted, or unclear item, and leave out one without an answer.
A run that failed for good checks too, except after a refused sign-in. When two sync jobs of one
connection read an item at the same time, only the readers of both answers stay until its next turn.

A missing `email` keeps the stored one. When the provider was asked and says that a person has no
verified address (any more), for example because the account was deleted, pass `email_ended=True`:
the address can belong to somebody else later.

Access can change between the listing and the download. When `download_file_content` reads the
item again, return a `Download` with the access that this answer shows. The engine then stores
what **both** the listing and the download allow, in the same transaction as the text, and never
more. The next listing puts the exact access back. Leave it out only when the text comes from the
listing itself or can never change. Set `narrows` in the simulated service and write `restrict`.

### Linked accounts

When readers can lack a verified address, let members prove which account is theirs. Set
`account_link` (`schemas/account_link.py`) in the registration and write `read_own_account`:

- `scopes` is the least that names the account. The app at the provider and its redirect address stay
  the same, so the page of the connector says when a scope has to be added to the app.
- `read_own_account` gets the token of the member once and returns the same id that `ItemAccess`
  lists as a reader. Return `None` for bots, apps, service and blocked accounts, and for an account
  of another tenant, workspace, or host than the connection.
- Use the address of the tenant when ids of people differ per tenant (`endpoint_params` and
  `account_link_values`).
- Set `shares_grant` when a second sign-in of the same account, or giving its token back, ends the
  first one. `read_own_account` is then also asked with the credential of the connection and an empty
  `sign_in`, so that this account is left alone.
- When the token answer does not name the tenant of a new connection, declare `connected_account` in the
  OAuth part of the registration: one call after the sign-in whose values are kept with the credential.
  A change of them ends links and stored readers, like `endpoint_params` and `token_metadata_fields`.
- Never store, log, or return the token. Rudix gives it back after the call, where
  the provider has an address for that.

Without `account_link` the connector offers no linking. Add the provider to
`tests/test_connector_account_link_providers.py`.

A permission-only change must reach Rudix: the delta reports such items, or the full pass
finds them. Say which in the provider's page.

## 4. Errors

| Situation | Raise |
|---|---|
| 401, revoked token | `ConnectorAuthError` |
| 403 on a source | `ConnectorPermissionError` |
| 429 | `ConnectorRateLimitError` with the provider's wait time |
| 5xx, timeout, connection error | `ConnectorProviderUnavailableError` |
| One unreadable item | `ConnectorContentError` |
| A paging token that repeats, or a page without a needed field | An error, never an endless loop or a silent stop |

The type decides what happens next, never the text, so do not raise a plain `RuntimeError` or
`ValueError`:

- **Temporary**: `ConnectorProviderUnavailableError`, `ConnectorRateLimitError`, network errors of
  `httpx`, HTTP 408, 425, 429 and 5xx, an answer that is no JSON. The run keeps its checkpoint, waits,
  and tries again, up to `CONNECTOR_SYNC_MAX_RETRIES` times without progress. Some sources answer a
  quota with 403: read the reason and raise `ConnectorRateLimitError`.
- **Permanent**: `ConnectorAuthError`, `ConnectorPermissionError`, and every other error. The run
  fails at once. People read the message of the connector errors, so write one plain sentence.
- **About one item**: `ConnectorContentError`. The item is left out and counted, the run goes on.

Paging rules the engine enforces:

- `has_more=True` needs a `next_cursor`. Without one the run fails with `listing_incomplete`.
- A cursor must not repeat within a run (`paging_loop`). Empty pages are fine, but only
  `CONNECTOR_SYNC_MAX_IDLE_PAGES` in a row without an item the run has not seen.
- One call (a page, a file, a batch of groups) must end within `CONNECTOR_SYNC_CALL_TIMEOUT_SECONDS`.
  It is cancelled after that, so return smaller pages instead of looping over many requests, and do
  not catch `asyncio.CancelledError`.
- A longer pause belongs to the engine: raise `ConnectorRateLimitError` instead of sleeping more
  than a few seconds in the adapter.

Messages and logs never hold tokens, item text, titles, people, or full addresses.

## 5. Security

- Read-only scopes. Hosts are fixed, or one validated host label (`endpoint_params`).
- Follow only next links on the expected host. Send the token only to that host; a redirect to
  a file host must not carry it.
- Limit file size while reading, page count per call, and depth of nested groups.

## 6. Tests

`backend/tests/test_connector_<name>*.py`, with recorded or handwritten answers served by
`httpx.MockTransport`. No network, no real accounts, no tokens. Cover:

- `run_adapter_contract_suite`;
- settings and memory: `test_connector_registry_contract.py` finds the connector by itself;
- full pass with several pages, then a change, an edit, a deletion, and a repeat without
  changes that gives the same hashes;
- every row of the error table;
- access: public, restricted, a group, a removed member, and an answer without permissions
  (`unknown`);
- a hostile next link, a redirect, an oversized file, and a bad host value.

### Simulated service

Every connector also needs `backend/tests/connector_simulation/providers/<name>.py`: a small
simulated service. Without it the suite fails. The same scenarios then run for the new connector
through the real path, from the sign-in to the stored document: changes, a stop at every page,
outages, limits, lost sign-ins, endless lists, two organizations, names in other scripts, and more.

- Write it from the provider's current API documentation, not from your adapter, and name the pages
  in `docs`. Only then does it find a wrong address, parameter, or scope.
- Be strict: declare every query parameter of a route, `check` values and headers, and let `paging`
  hand out the tokens. Anything else fails the test.
- Subclass `Service`: `seed` fills the account and `expected`, `edit`, `new`, `rename`, `move`,
  `delete`, and `access_lost` change it, `add_odd` and `add_sparse` add strange items. Say in
  `arrives` when a change must arrive, and in `unsupported` why something does not apply.
- `box.py` is a good first example, `zendesk.py` one with a host per customer.

Run `make connector-check`, then `make connector-coverage` to write
[the table](./connectors/TEST_COVERAGE.md) anew.

### Page

Write one page `docs/connectors/<name>.md`: what is synced, setup at the provider, scopes and
why, access rules, limits, and what the tests cannot prove.

Add the connector to a group in `backend/tests/connector_simulation/catalog.py` with one line on what
can be searched, then run `make connector-catalog`. It writes [the list of all connectors](./CONNECTORS.md)
and the table in `README.md`. A test fails when a page or an entry is missing.
