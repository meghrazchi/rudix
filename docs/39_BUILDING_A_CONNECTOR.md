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

## 2. What the adapter gets and returns

- `decrypted_credential` holds the token (`access_token`), the connection's config values (as
  named in `config_schema`), and values kept from sign-in (`token_metadata_fields`).
- `list_items` is the full pass. `delta_sync` returns changes since the cursor. A run without a
  stored cursor is a full pass; items it does not see are removed, so an incomplete full pass
  must raise instead of ending early.
- After a full pass the next cursor is the cursor of its **last page request**. Put what the
  first delta needs in every full cursor (for example `started_at`), and make the delta accept
  it. When a full pass has one page its cursor is empty and the next run is a full pass again;
  return a page with `has_more=True` first when that must be avoided.
- `content_hash` covers only text that is embedded. A status, access, or reaction change must
  not change it unless that text is in the document.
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
- full pass with several pages, then a change, an edit, a deletion, and a repeat without
  changes that gives the same hashes;
- every row of the error table;
- access: public, restricted, a group, a removed member, and an answer without permissions
  (`unknown`);
- a hostile next link, a redirect, an oversized file, and a bad host value.

Write one page `docs/connectors/<name>.md`: what is synced, setup at the provider, scopes and
why, access rules, limits, and what the tests cannot prove.
