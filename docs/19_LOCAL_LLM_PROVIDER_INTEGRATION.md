# 19 — Local LLM Provider Integration

This guide covers how to configure, run, secure, evaluate, and roll out local LLM providers in Rudix across development, staging, and production environments.

Rudix routes all generation and embedding work through a unified provider interface. A local OpenAI-compatible endpoint can replace cloud providers without any change to the core RAG pipeline.

Related features: F218 (local adapter), F220 (model profiles), F222 (Compose profiles), F223 (routing + fallback), F225 (governance), F226 (evaluation gates), F228 (provider observability).

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  ChatRequest / EmbedRequest                                      │
└──────────────┬──────────────────────────────────────────────────┘
               │
               ▼
       resolve_task_profile()          ← OrgModelProfile or env default
               │
               ▼
       check_provider_governance()     ← local_only_mode, allowed_provider_profiles
               │
          ┌────┴─────┐
          │  primary  │   OpenAICompatibleChatProvider (local)
          └────┬──────┘         AsyncOpenAI(base_url=LOCAL_LLM_BASE_URL)
               │  transient error + feature_enable_provider_fallback=True
               ▼
          ┌─────────────┐
          │  fallback   │   cloud provider (OpenAI) — NOTE: sends document context externally
          └─────────────┘
```

### Provider types

| `LLM_DEFAULT_PROVIDER` | What it uses |
|---|---|
| `openai` (default) | OpenAI API (`OPENAI_API_KEY` required) |
| `local` | `LOCAL_LLM_BASE_URL` — any OpenAI-compatible endpoint |

| `EMBEDDING_DEFAULT_PROVIDER` | What it uses |
|---|---|
| `openai` (default) | OpenAI embeddings API |
| `local` | `LOCAL_EMBEDDING_BASE_URL` — any `/v1/embeddings`-compatible endpoint |

Compatible local providers:
- **Ollama** — `make up-ollama`, base URL `http://ollama:11434/v1`
- **vLLM** — `make up-vllm`, base URL `http://vllm:8000/v1`
- **LiteLLM gateway** — `make up-litellm`, base URL `http://litellm:4000`
- **LocalAI**, **llama.cpp**, any server that implements the OpenAI chat completions API

### Provider request contract (R11-04)

Every chat adapter takes the same `ChatCompletionRequest`
(`backend/app/domains/ai/providers/protocols.py`). Besides the original `prompt` and
`system_message`, a request may carry these optional parts, all defaulting to the original
behaviour:

| Field | Meaning |
|---|---|
| `messages` | A whole conversation (`system`, `user`, `assistant`, `tool` turns, text or text parts). Replaces `prompt`, which must then be empty; `system_message` is sent first unless it is empty or the first message is a system message. |
| `tools`, `tool_choice` | Native tool calling. `tool_choice` is `auto`, `none`, `required`, or the name of a declared tool. When native tools are sent, JSON object mode is left out even though `json_mode` defaults to true (it would force a JSON text reply instead of a tool call); a `response_schema` is still sent. |
| `cache_hints` | Prompt-cache breakpoints (after the system message, the tool list, or a message). A message hint's `message_index` counts positions in `messages`, before `system_message` is put first. |
| `response_schema` | A JSON Schema for structured output; implies JSON output. |

Inconsistent combinations (a `tool_choice` naming an undeclared tool, a cache hint pointing
past the last message, a tool turn without `tool_call_id`) are rejected when the request is
built (and again before an adapter sends it), with a message that names the field and never
echoes content. A request must not be changed after it is built.

Results (`ChatCompletionResponse`) add `tool_calls` (id, name, and the model's JSON argument
text, which callers validate before running anything), a provider-neutral `stop_reason`
(`end_turn`, `max_tokens`, `tool_use`, `content_filter`, `other`), `cached_input_tokens`, and
`cache_write_tokens`.

Adapters accept every field and drop what their provider does not support, so callers never
branch on the provider. What is sent natively is recorded per provider as
`ProviderCapabilities` in the capability registry:

| Provider | Native tools | Prompt caching | JSON schema output | Max context | Embeddings |
|---|---|---|---|---|---|
| `openai` | yes | automatic (`cache_hints` not needed) | yes | per model | yes |
| `local` | no | no | no (JSON object mode) | served model | yes |
| `anthropic` | yes | explicit (`cache_hints` become `cache_control`) | yes (`output_config.format`) | per model (catalogue) | no |
| `gemini` | yes | implicit (`cache_hints` not needed; cached tokens reported) | yes (`response_json_schema`) | per model (catalogue) | yes (catalogue dimensions) |

For `local`, tools and `tool_choice` are not sent, tool results become plain user turns,
text parts are joined, and a `response_schema` falls back to JSON object mode (when
`LOCAL_LLM_JSON_MODE_ENABLED`). Streaming sends the same request without native tools (tool
turns are flattened as for `local`), because tool-call deltas are not surfaced on the stream
yet; use `complete` for tool calling. The contract is enforced by `backend/tests/test_provider_contract.py`
against recorded responses (no network) for the OpenAI-compatible adapters; the Anthropic
adapter's contract (legacy text result, tools turning default JSON mode off, tool-call and
stop-reason mapping, cached tokens, safe errors) is enforced by
`backend/tests/test_anthropic_adapter.py` and `backend/tests/test_anthropic_errors_and_wiring.py`
against recorded Anthropic responses, and the Gemini adapters' contract by
`backend/tests/test_gemini_adapter.py`, `backend/tests/test_gemini_errors_and_wiring.py`, and
`backend/tests/test_gemini_embeddings.py` against recorded Gemini responses.

### Anthropic adapter (R11-05)

`AnthropicChatProvider` (`backend/app/domains/ai/providers/anthropic/`) calls the Anthropic
Messages API through the official `anthropic` SDK (SDK retries off; Rudix's own retries,
circuit breaker, and organization slots apply as for OpenAI). With
`LLM_DEFAULT_PROVIDER=anthropic` it uses the platform key `ANTHROPIC_API_KEY`; organization
keys are resolved in R11-07. When no model profile applies, the platform default model follows
`LLM_DEFAULT_PROVIDER`: `ANTHROPIC_LLM_MODEL` for `anthropic`, `LOCAL_LLM_MODEL` (when set) for
`local`, otherwise `OPENAI_LLM_MODEL`. This covers the answer, the auxiliary calls (query
rewriting, conflict detection, grounded verification, answer refiner), evaluation runs that name
no model, and the `llm_model` reported by the readiness check.

Request mapping:

- `system_message` and any `system` messages go to the top-level `system` field; the other
  turns keep their order. `tool` turns become `tool_result` blocks (results of parallel calls
  share one user turn); assistant `tool_calls` become `tool_use` blocks.
- `cache_hints` become `cache_control` on the system, tool, or message block named, at most
  four per request (the API limit; later hints are dropped). `ttl_seconds` above 300 asks for
  the one-hour cache, otherwise the five-minute default. The API needs every one-hour
  breakpoint before any five-minute one in prompt order (tools, system, messages), so a
  one-hour breakpoint after a five-minute one is sent as five minutes.
- A `response_schema` is sent as structured output (`output_config.format`). Plain JSON mode
  adds the instruction "Respond with a single JSON object and nothing else." to the system
  text; with `ANTHROPIC_FORCED_TOOL_CHOICE_ENABLED=true` (non-streamed calls only) it uses a
  tool-forced schema instead, and the tool input becomes the answer text. Native tools turn
  plain JSON mode off, as for OpenAI.
- `tool_choice` `required` and a named tool are sent as `any` and `tool` only when
  `ANTHROPIC_FORCED_TOOL_CHOICE_ENABLED=true`; otherwise they become `auto` (current Claude
  models reject forced tool choice).
- `temperature` is sent only with `ANTHROPIC_SEND_SAMPLING_PARAMS=true` (current Claude models
  reject non-default sampling parameters). `max_tokens` is the request's, else
  `ANTHROPIC_MAX_OUTPUT_TOKENS`.
- Streamed calls send no native tools (tool turns are flattened), as for the other adapters.

Results: text blocks are joined (thinking blocks are skipped), `tool_use` blocks become
`tool_calls`, and `stop_reason` is mapped (`stop_sequence` to `end_turn`,
`model_context_window_exceeded` to `max_tokens`, `refusal` to `content_filter`). Usage:
`prompt_tokens` is `input_tokens` plus cache reads plus cache writes (Anthropic's
`input_tokens` excludes both), `cached_input_tokens` is `cache_read_input_tokens`, and
`cache_write_tokens` is `cache_creation_input_tokens`; streamed chunks carry the same counts
(`message_start` for input, `message_delta` for output).

Known limitations (follow-up with R11-07 and the agents work):

- Thinking blocks are not kept on the result, and assistant turns are rebuilt from text and
  `tool_calls` only. Anthropic asks for thinking blocks to be sent back unchanged in tool-use
  loops, so a multi-turn native tool loop through this adapter loses the reasoning context and
  may be rejected by models that need the thinking block before `tool_use`. No current caller
  runs a native Anthropic tool loop. The planned fix keeps the raw blocks in an opaque provider
  state on the result and replays them for assistant `tool_use` turns.
- No `output_config.effort` is sent, so the model's API default effort applies (`medium` on
  Claude Opus 5.5). There is no Rudix setting for it yet.

Errors (messages name the HTTP status and the API error type only, never the SDK's message,
the prompt, or key material):

| Anthropic | Provider error | Retried / breaker |
|---|---|---|
| 401 | `ProviderAuthenticationError` (`credential_invalid`); the adapter's `on_auth_failure` hook runs first so the caller can mark the credential `invalid` | no |
| 403 | `ProviderPolicyBlockedError` | no |
| 413, or 400 "prompt is too long" | `ProviderContextLengthError` | no |
| 429 | `ProviderQuotaExceededError` with `retry_after_seconds` | retried, not counted |
| 529 or `overloaded_error` | `ProviderOverloadedError` with `retry_after_seconds` | retried, counted |
| 504 / timeout (HTTP client or `TimeoutError`) | `ProviderTimeoutError` | retried, counted |
| 500 / other 5xx / unreachable | `ProviderInternalError` / `ProviderUnavailableError` | retried, counted |
| `stop_reason: refusal` (HTTP 200) | `ProviderContentFilterError` | no |
| other 4xx | `InvalidProviderResponseError` | no |

`LLMService` waits for a provider's `Retry-After` (rate limit, overload) when it is longer than
its own backoff, capped at `LLM_RETRY_MAX_SECONDS`.

Anthropic has no embeddings: `EMBEDDING_DEFAULT_PROVIDER=anthropic` is rejected at startup and
the factory raises `UnsupportedCapabilityError` (R11-08 handles organizations whose only key
is Anthropic). The model catalogue comes from `ANTHROPIC_CHAT_MODELS`
(`model_name:context_window`, comma-separated), not from code; a malformed catalogue fails
startup.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | unset | Platform key; required when `LLM_DEFAULT_PROVIDER=anthropic` and LLM or evaluation features are on. Never logged or returned. |
| `ANTHROPIC_LLM_MODEL` | `claude-opus-5-5` | Model used when a request names none |
| `ANTHROPIC_CHAT_MODELS` | `claude-opus-5-5:1000000,claude-sonnet-5-5:1000000,claude-haiku-5-5:1000000` | Catalogue registered in the capability registry |
| `ANTHROPIC_MAX_OUTPUT_TOKENS` | `16000` | `max_tokens` when a request sets none |
| `ANTHROPIC_TIMEOUT_SECONDS` | `60` | HTTP timeout per call |
| `ANTHROPIC_SEND_SAMPLING_PARAMS` | `false` | Send `temperature` (only for models that accept it) |
| `ANTHROPIC_FORCED_TOOL_CHOICE_ENABLED` | `false` | Send forced tool choice and use the tool-forced JSON schema (only for models that accept it) |

### Utility model profile (R12-02)

The auxiliary chat stages (query rewriting, reranking, conflict detection, grounded
verification, answer refiner) use the `utility` task type ("Helper tasks" on the model profiles
page) so a smaller, cheaper model can serve them. Resolution order per organization: its
`utility` profile, then `UTILITY_LLM_PROVIDER` / `UTILITY_LLM_MODEL` when set, then its resolved
`chat` profile. Nothing changes until one of the first two is set. `AUX_STAGE_TASK_TYPES`
(`stage=chat|utility`, comma-separated, stages `rewrite`, `rerank`, `conflict`, `verifier`,
`refiner`, `repair`) pins single stages to the chat model, for example `verifier=chat`. Answer generation,
tree search, and agent runs are unaffected. Setting only `UTILITY_LLM_PROVIDER` uses that
provider's own default model; an unknown provider, or a hosted one without its platform key,
fails at startup. The organization provider resolver, `disabled_models`, and organization keys
apply to the utility provider on every call. F225 governance applies through that resolver, so
only when organization model credentials are enabled (`FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`
and the organization flag). A deployment-wide `UTILITY_LLM_*` overrides an organization's chat
profile for helper stages, except when the organization's governance policy blocks that
provider (local-only mode or an allow list): helper stages then stay on the chat profile.

| Variable | Default | Meaning |
|---|---|---|
| `UTILITY_LLM_PROVIDER` | empty | Provider of the deployment-wide helper model; empty keeps the chat provider |
| `UTILITY_LLM_MODEL` | empty | Helper model; empty keeps the chat model |
| `AUX_STAGE_TASK_TYPES` | empty | Per-stage pins, `stage=chat` or `stage=utility` |

### Dedicated reranker (R12-03)

The reranker is chosen per organization by the `rerank` task type ("Source ranking" on the
model profiles page): `provider_type` names the adapter (`llm_listwise`, `api`, `local`) and
`base_model` the rerank model (ignored by `llm_listwise`, whose LLM is the `utility` profile).
Without an organization profile, `RERANK_DEFAULT_ADAPTER` applies. `RERANK_DEFAULT_PROVIDER`
and `RERANK_DEFAULT_MODEL_NAME` keep their meaning: the LLM provider and model of the listwise
reranker. `llm_listwise` stays the default until the R12-11 evaluation gate shows a dedicated
reranker is at least as accurate, with confidence calibration re-checked for that adapter
(rerank scores feed confidence scoring, and their scale differs per adapter). Saving a `local`
profile needs `RERANK_LOCAL_URL`, and an `api` profile needs `RERANK_API_URL` unless
organization keys are on (`rerank_endpoint_not_configured`).

The `api` and `local` adapters (`backend/app/domains/ai/providers/rerank/`) post JSON over
HTTP. Cohere style sends `{"model", "query", "documents", "top_n"}` and reads
`{"results": [{"index", "relevance_score"}]}` (Cohere, Jina, Voyage, vLLM, LiteLLM, Infinity);
TEI style sends `{"query", "texts", "raw_scores": false, "truncate": true}` and reads
`[{"index", "score"}]`. Scores are clamped to `[0, 1]`. HTTP errors become provider errors with
fixed messages (the endpoint's body is never echoed); any failure keeps the vector order. Calls
are traced through `trace_llm_call` (operation `rerank`) and recorded in the token ledger under
stage `rerank`, costed with `MODEL_PRICE_CATALOG` or `RERANK_*_COST_PER_MILLION_TOKENS_USD`.

| Variable | Default | Meaning |
|---|---|---|
| `RERANK_DEFAULT_ADAPTER` | `llm_listwise` | Adapter without an organization `rerank` profile; `api` needs `RERANK_API_URL`, `local` needs `RERANK_LOCAL_URL` (checked at startup) |
| `RERANK_API_URL` | empty | Full URL of the hosted rerank route |
| `RERANK_API_MODEL` | empty | Hosted rerank model; set it so organization `rerank` key verification also checks the model |
| `RERANK_API_KEY` | empty | Platform key of the hosted endpoint (secret) |
| `RERANK_API_TIMEOUT_SECONDS` | `10` | HTTP timeout of a hosted call |
| `RERANK_LOCAL_URL` | empty | Full URL of the self-hosted rerank route |
| `RERANK_LOCAL_MODEL` | empty | Self-hosted model name (sent in Cohere style) |
| `RERANK_LOCAL_API_STYLE` | `tei` | `tei` or `cohere` |
| `RERANK_LOCAL_API_KEY` | empty | Optional bearer token of the self-hosted endpoint (secret) |
| `RERANK_LOCAL_TIMEOUT_SECONDS` | `10` | HTTP timeout of a self-hosted call |
| `RERANK_SCORE_CACHE_ENABLED` | `true` | Per-chunk score cache of the dedicated adapters |
| `RERANK_SCORE_CACHE_TTL_SECONDS` | `3600` | Score cache TTL |
| `RERANK_LLM_EARLY_EXIT_SCORE_GAP` | `0` | Listwise early exit on the top-two vector score gap (0 = off) |

The listwise candidate text cap is the existing `RERANK_DEFAULT_CANDIDATE_CHARS` (default
2000, also per RAG profile); the dedicated adapters use the same cap.

### Gemini adapters (R11-06)

`GeminiChatProvider` and `GeminiEmbeddingProvider` (`backend/app/domains/ai/providers/gemini/`)
call the Gemini Developer API through the official `google-genai` SDK (SDK retries off, never
Vertex AI from the environment; Rudix's own retries, circuit breaker, and organization slots
apply as for OpenAI). With `LLM_DEFAULT_PROVIDER=gemini` or `EMBEDDING_DEFAULT_PROVIDER=gemini`
they use the platform key `GEMINI_API_KEY`; organization keys are resolved in R11-07. When no
model profile applies, the platform default chat model for `gemini` is `GEMINI_LLM_MODEL`.

Request mapping (`generate_content`):

- `system_message` and any `system` messages become `system_instruction`; the other turns keep
  their order with roles `user` and `model`.
- Assistant `tool_calls` become `function_call` parts; `tool` turns become `function_response`
  parts in a user turn (results of parallel calls share one turn), named after the call they
  answer. A tool result whose `tool_call_id` matches no earlier assistant call is rejected with
  `InvalidChatRequestError`. Gemini often returns function calls without ids; the adapter then
  makes `gemini_call_<n>` ids and never sends them back to the API.
- `tools` become `function_declarations` (JSON Schema parameters); `tool_choice` maps to the
  function-calling mode: `auto` AUTO, `none` NONE, `required` ANY, a tool name ANY limited to
  that function.
- A `response_schema` is sent as `response_json_schema` with `response_mime_type`
  `application/json`; plain JSON mode sends the MIME type only. Native tools turn plain JSON
  mode off, as for OpenAI; a `response_schema` sent with native tools becomes a system
  instruction (Gemini 2.5 models reject JSON output together with function calling).
- `cache_hints` are ignored: Gemini caches repeated prompt prefixes implicitly.
- `temperature` is sent only with `GEMINI_SEND_SAMPLING_PARAMS=true` (Gemini 3 models are tuned
  for the default temperature); `max_output_tokens` only when the request sets `max_tokens`.
- Streamed calls send no native tools (tool turns are flattened), as for the other adapters.

Results: text parts are joined (thought parts are skipped), `function_call` parts become
`tool_calls` (`STOP` with function calls is reported as `tool_use`), and `finish_reason` is
mapped (`STOP` to `end_turn`, `MAX_TOKENS` to `max_tokens`, other reasons to `other`). Usage:
`prompt_tokens` is `prompt_token_count` (which includes cached content) plus
`tool_use_prompt_token_count`, `completion_tokens` is `candidates_token_count` plus
`thoughts_token_count` (thinking is billed as output), `cached_input_tokens` is
`cached_content_token_count`, and `cache_write_tokens` is 0. Streamed chunks carry the usage so
far; the last one has the final counts. Cached prompt tokens are reported on the final
(`finish_reason`) chunk only, so `rudix_llm_cached_prompt_tokens_total` counts them once per call.

Safety: a prompt with `prompt_feedback.block_reason`, or a candidate finishing with `SAFETY`,
`RECITATION`, `BLOCKLIST`, `PROHIBITED_CONTENT`, `SPII`, or an image safety reason, raises
`ProviderContentFilterError` naming the reason only (also mid-stream).

Known limitations: thought signatures are not kept on the result, so a multi-turn native
function-calling loop on Gemini 3 models (which require them) may be rejected; Gemini 2.5
models accept the turns without them. No current caller runs a native Gemini tool loop.
Explicit context caches (`cachedContents`) are not created.

Errors (messages name the HTTP status and the API status token only, never the SDK's message,
the response body, the prompt, or key material):

| Gemini | Provider error | Retried / breaker |
|---|---|---|
| 401, or 400/403 with `API_KEY_INVALID` / `API_KEY_EXPIRED` / `API_KEY_SERVICE_BLOCKED` ("API key not valid") | `ProviderAuthenticationError` (`credential_invalid`); the `on_auth_failure` hook runs first | no |
| other 403 | `ProviderPolicyBlockedError` | no |
| 413, or 400 "exceeds the maximum number of tokens" | `ProviderContextLengthError` | no |
| 429 `RESOURCE_EXHAUSTED` | `ProviderQuotaExceededError` with `retry_after_seconds` from `RetryInfo.retryDelay` or `Retry-After` | retried, not counted |
| 503 `UNAVAILABLE` (model overloaded) | `ProviderOverloadedError` with `retry_after_seconds` | retried, counted |
| 504 / timeout (HTTP client or `TimeoutError`) | `ProviderTimeoutError` | retried, counted |
| 500 / other 5xx / unreachable | `ProviderInternalError` / `ProviderUnavailableError` | retried, counted |
| blocked prompt or safety finish (HTTP 200) | `ProviderContentFilterError` | no |
| other 4xx | `InvalidProviderResponseError` | no |

Embeddings (`embed_content`): the model must be in `GEMINI_EMBEDDING_MODELS`
(`model_name:dimension`); its dimension is sent as `output_dimensionality`, every returned
vector is checked against it, and a batch that returns another number of vectors fails with
`InvalidProviderResponseError`, so a vector of the wrong size never reaches Qdrant. The
dimension is recorded in the capability registry (`embedding_dimension`) and is the one R11-08
stores with the index. With `EMBEDDING_DEFAULT_PROVIDER=gemini`, `GEMINI_EMBEDDING_MODEL` must
be in the catalogue and its dimension must equal `QDRANT_VECTOR_SIZE`, or startup fails.
`GEMINI_EMBEDDING_MODEL` (not `OPENAI_EMBEDDING_MODEL`) is then the default embedding model
everywhere: ingestion embeddings, chunk metadata, the vector-index target (legacy mode and new
generations), query embeddings, evaluation re-ingest, the env-default embeddings profile, and the
model diagnostics card and probe.
Texts go in batches of `GEMINI_EMBEDDING_BATCH_SIZE` (at most 100, the API limit) and come back
in input order. Vectors are L2-normalised (Gemini normalises only full-size output). The
Gemini Developer API reports no embedding token usage, so `prompt_tokens` is estimated as
characters / 4. Changing the embedding model or dimension after documents are indexed needs a
reindex (see "Embedding dimension mismatch" below).

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | unset | Platform key; required when `LLM_DEFAULT_PROVIDER=gemini` (LLM or evaluation features on) or `EMBEDDING_DEFAULT_PROVIDER=gemini` (embeddings on). Never logged or returned. |
| `GEMINI_LLM_MODEL` | `gemini-2.5-flash` | Chat model used when a request names none |
| `GEMINI_CHAT_MODELS` | `gemini-2.5-pro:1048576,gemini-2.5-flash:1048576,gemini-2.5-flash-lite:1048576` | Chat catalogue (`model_name:context_window`) |
| `GEMINI_EMBEDDING_MODEL` | `gemini-embedding-001` | Embedding model used when a request names none |
| `GEMINI_EMBEDDING_MODELS` | `gemini-embedding-001:3072` | Embedding catalogue (`model_name:dimension`, dimension at most 8192) |
| `GEMINI_EMBEDDING_MAX_INPUT_TOKENS` | `2048` | Input limit recorded for embedding models in the capability registry |
| `GEMINI_EMBEDDING_BATCH_SIZE` | `100` | Texts per `embed_content` call (1-100) |
| `GEMINI_BASE_URL` | `https://generativelanguage.googleapis.com/` | Gemini Developer API endpoint, always passed to the SDK (its `GOOGLE_GEMINI_BASE_URL` fallback is never used) |
| `GEMINI_TIMEOUT_SECONDS` | `60` | HTTP timeout per call |
| `GEMINI_SEND_SAMPLING_PARAMS` | `false` | Send the request `temperature` |

### Organization-aware provider resolution (R11-07)

With `FEATURE_ENABLE_ORG_MODEL_CREDENTIALS=false` (the default) every model call uses the
platform keys above exactly as before. When it is on, every chat and embedding call made for an
organization picks the key itself, on each call:

1. the organization's `active` key for the provider (`credential_source=organization`);
2. else the platform key, when `PLATFORM_KEY_FALLBACK_ENABLED=true` (the default, decision D2)
   and the organization has not set `own_keys_only` (`credential_source=platform`);
3. else the call fails with `ProviderNotConfiguredError`, whose message is always
   `provider_not_configured` (no provider, key, or organization detail). Chat answers it as the
   usual generic generation failure.

| Case | Result |
|---|---|
| Key `active` | That key; the platform key is never tried for the call. |
| Key `invalid` (the provider rejected it) | Refused with `provider_not_configured` until an owner sets a new key; never a silent move to the platform key. |
| Key revoked, or none | Platform key when allowed, else refused. |
| `local` provider | Platform configuration (organizations do not store local keys). |
| F225 `local_only_mode` with `openai`, `anthropic`, or `gemini` | `ProviderNotAllowedError` before any key is read. |
| Provider outside a non-empty `allowed_provider_profiles` | `ProviderNotAllowedError`. |
| Chat model in `org_model_provider_settings.disabled_models` | Replaced by `fallback_model` when that one is not disabled, else `ModelProfileNotAllowedError` (`model_disabled`). Embedding models are not switched (vectors of two models cannot share an index; see R11-08). |

How the organization is found: `default_provider_factory.get_chat_provider(key)` and
`get_embedding_provider(key)` return routed providers that read the tenant context of the call
(set by authentication, the chat pipeline, and every worker task that carries
`organization_id`), so `LLMService`, auxiliary stages, rerank, query and ingestion embeddings,
graph extraction, agent tools, evaluations, and the diagnostics probe all use the organization's
key without code changes. `get_chat_provider_for(ProviderContext(...), key)` and
`get_embedding_provider_for(...)` bind one organization explicitly and refuse a call made inside
another organization's tenant context (`ProviderContextMismatchError`). A call with no
organization at all (scripts, beat tasks) uses the platform key and logs
`provider.factory.unscoped_call` once per provider and process.

Caching and rotation:

- The resolution state (credential ids, versions, statuses, `own_keys_only`, disabled and
  fallback models, governance) is cached under the organization's cache scope (namespace
  `provider_resolution`, TTL `CACHE_TTL_POLICIES_SECONDS`). Writes to
  `org_provider_credentials`, `org_model_provider_settings`, or
  `organization_governance_policies` bump the organization's cache version on commit.
- The encrypted key is read and decrypted only to build a client. Clients live in a per-process
  LRU keyed by `(organization, provider, credential id, credential version)`
  (`PROVIDER_CLIENT_CACHE_MAX_SIZE`, default 256; `PROVIDER_CLIENT_CACHE_TTL_SECONDS`, default
  3600); the decrypted key exists only inside the SDK client. The credential id is part of the
  key because a credential added after a revoke starts again at version 1: the client built from
  the revoked key is never reused for it, and an auth failure on that old client marks only the
  revoked row, never the new one. Storing a client drops every other client of the same
  organization and provider. A rotate builds a new client and drops the old version; a revoke or
  an `invalid` key drops the clients on the next call (`ProviderFactory.drop_org_clients` drops
  them at once).
- Organization-key clients use the platform base URLs and timeouts; the credential's
  `base_url` column is not used until the host allowlist of R11-09 exists.
- `last_used_at` is written at most once per hour per key and process.

Failures:

- Circuit breakers on organization keys are per `(organization, provider, model)`, so one
  organization's failing key cannot open the breaker for the others. These breakers count
  transitions in `rudix_llm_breaker_transitions_total` with `scope="organization"` (platform
  breakers use `scope="platform"`) but set no `rudix_llm_breaker_state` gauge (no organization
  label); the transition log carries `organization_id`.
- A governance block (`local_only_mode` or a provider outside the allow list) raises
  `provider_not_allowed` with a code-only reason (`local_only_mode`, `not_in_allow_list`); the
  provider and the allow list go to the `provider.governance.not_allowed` log line only.
- When the provider rejects an organization key (`ProviderAuthenticationError`: an OpenAI
  `401`, or an Anthropic or Gemini authentication error), the clients are
  dropped, the credential is marked `invalid` (`last_error_code=auth_failed`, event
  `marked_invalid`), the owners get the `security_alert` email naming the provider only, and the
  error propagates: the call is not retried on the platform key. An OpenAI `403`
  (`PermissionDeniedError`: the key is valid but not allowed this model or project) stays a
  policy block and leaves the key `active`. Local OpenAI-compatible servers never mark a key
  invalid (they use platform configuration).
- The admin probe (`POST /admin/model-providers/test`) runs on the caller's organization key and
  reports a missing, invalid, or disallowed key as `configuration_error` with a safe message.

The switch is also the F159 flag `org_model_credentials`: with the environment switch on, an
organization override set to `false` keeps that organization on the platform keys with no
organization policy applied. Turning the flag on for one organization while the environment
switch is off is not supported: the environment switch is the master switch, and an organization
without an override inherits it. For a staged rollout, create `false` overrides first (see
docs/36_ORGANIZATION_MODEL_KEYS.md, Rollout).

| Variable | Default | Purpose |
|---|---|---|
| `FEATURE_ENABLE_ORG_MODEL_CREDENTIALS` | `false` | Organization-aware resolution on or off |
| `PLATFORM_KEY_FALLBACK_ENABLED` | `true` | Organizations without their own key use the platform key |
| `PROVIDER_CLIENT_CACHE_MAX_SIZE` | `256` | Organization-key clients kept per process |
| `PROVIDER_CLIENT_CACHE_TTL_SECONDS` | `3600` | Age after which a client is rebuilt |

---

## Quick start (Ollama, development)

### 1. Copy and configure environment

Start from `.env.example` (`cp .env.example .env`; its local model section lists
every `LOCAL_LLM_*` variable) and set these in your `.env`:

```env
LLM_DEFAULT_PROVIDER=local
LOCAL_LLM_BASE_URL=http://ollama:11434/v1
LOCAL_LLM_MODEL=llama3.2
LOCAL_LLM_PROVIDER_KIND=ollama
LOCAL_LLM_JSON_MODE_ENABLED=false
LOCAL_LLM_TIMEOUT_SECONDS=60
```

### 2. Start Ollama and pull a model

```bash
make up-ollama
make pull-local-model     # pulls OLLAMA_MODEL (default: llama3.2)
```

### 3. Restart the API

```bash
docker compose restart api worker
```

The startup probe will log `INFO: local LLM reachable at http://ollama:11434/v1` if the connection succeeds, or `WARNING: local LLM not reachable` if it does not (startup still completes — the probe is non-fatal).

### 4. Enable the feature flag

```env
FEATURE_ENABLE_LOCAL_LLM_PROFILES=true
```

Without this flag, the model profile UI is hidden from admins and `PUT /model-profiles/chat` returns a 422 policy violation for `local_llm_disabled`.

---

## Environment variables

### Chat (generation) provider

| Variable | Default | Description |
|---|---|---|
| `LLM_DEFAULT_PROVIDER` | `openai` | Set to `local` to route all generation through the local endpoint. |
| `LOCAL_LLM_BASE_URL` | _(none)_ | Base URL of the OpenAI-compatible server, e.g. `http://ollama:11434/v1`. Required when `LLM_DEFAULT_PROVIDER=local`. |
| `LOCAL_LLM_MODEL` | _(empty)_ | Model name to pass in the `model` field of chat completion requests. |
| `LOCAL_LLM_PROVIDER_KIND` | `generic` | Provider hint for logging and diagnostics. Use `ollama`, `vllm`, `litellm`, or `generic`. |
| `LOCAL_LLM_TIMEOUT_SECONDS` | `30` | Request timeout. Increase to 120+ for large models or long prompts. |
| `LOCAL_LLM_JSON_MODE_ENABLED` | `true` | Set to `false` for providers that do not support `response_format=json_object` (Ollama, LocalAI). |
| `LOCAL_LLM_API_KEY` | _(empty)_ | API key for gateway authentication. Optional — defaults to `not-required` when unset. Never commit real keys. |

### Embedding provider

| Variable | Default | Description |
|---|---|---|
| `EMBEDDING_DEFAULT_PROVIDER` | `openai` | Set to `local` to route embeddings through the local endpoint. |
| `LOCAL_EMBEDDING_BASE_URL` | _(none)_ | Base URL with `/v1/embeddings` support. Required when `EMBEDDING_DEFAULT_PROVIDER=local`. |
| `LOCAL_EMBEDDING_MODEL` | _(empty)_ | Embedding model name. Required when `EMBEDDING_DEFAULT_PROVIDER=local`. |
| `LOCAL_EMBEDDING_TIMEOUT_SECONDS` | `30` | Request timeout for embedding calls. |
| `LOCAL_EMBEDDING_API_KEY` | _(empty)_ | API key for gateway authentication. Optional. Never commit real keys. |

### Feature flags

| Variable | Default | Description |
|---|---|---|
| `FEATURE_ENABLE_LOCAL_LLM_PROFILES` | `false` | Enables local provider in model profile UI and API validation. |
| `FEATURE_ENABLE_LOCAL_EMBEDDING_PROFILES` | `false` | Enables local provider for embedding task profiles. |
| `FEATURE_ENABLE_PROVIDER_FALLBACK` | `false` | Enables cloud fallback when local provider fails. See [Security](#security-and-privacy). |

### Container image and resource limits

| Variable | Default | Description |
|---|---|---|
| `OLLAMA_IMAGE` | `ollama/ollama:latest` | Ollama container image tag. |
| `OLLAMA_MODEL` | `llama3.2` | Model pulled by `make pull-local-model`. |
| `OLLAMA_MEMORY_LIMIT` | `8g` | Docker memory limit for the Ollama container. |
| `VLLM_IMAGE` | `vllm/vllm-openai:latest` | vLLM container image tag. |
| `VLLM_MODEL` | `mistralai/Mistral-7B-v0.1` | Model served by vLLM (passed as `--model` arg). |
| `VLLM_MAX_MODEL_LEN` | `4096` | Maximum context length. |
| `VLLM_MEMORY_LIMIT` | `16g` | Docker memory limit for the vLLM container. |
| `VLLM_HF_TOKEN` | _(empty)_ | HuggingFace token for gated models. Never commit. |
| `VLLM_GPU_COUNT` | `1` | GPU count (GPU pass-through must be uncommented in `docker-compose.yml`). |
| `LITELLM_IMAGE` | `ghcr.io/berriai/litellm:main-latest` | LiteLLM container image. |
| `LITELLM_MEMORY_LIMIT` | `2g` | Docker memory limit for LiteLLM. |
| `LITELLM_LOG_LEVEL` | `WARNING` | LiteLLM log verbosity. |
| `LITELLM_MASTER_KEY` | `sk-local-dev-change-me` | Gateway API key. Rotate before sharing with team. Never commit real keys. |

---

## Docker Compose profiles

Local model services are declared as Docker Compose named profiles. They are **not started by `docker compose up`** unless explicitly requested. This keeps the default stack lightweight.

```
┌────────────┬──────────────────┬───────────────────────────────┐
│ Profile    │ Make target      │ Rudix env vars                │
├────────────┼──────────────────┼───────────────────────────────┤
│ ollama     │ make up-ollama   │ LOCAL_LLM_BASE_URL=           │
│            │                  │   http://ollama:11434/v1      │
├────────────┼──────────────────┼───────────────────────────────┤
│ vllm       │ make up-vllm     │ LOCAL_LLM_BASE_URL=           │
│            │                  │   http://vllm:8000/v1         │
├────────────┼──────────────────┼───────────────────────────────┤
│ litellm    │ make up-litellm  │ LOCAL_LLM_BASE_URL=           │
│            │                  │   http://litellm:4000         │
└────────────┴──────────────────┴───────────────────────────────┘
```

Local services bind to the **internal Docker network only** — no host ports are exposed by default. If you need to reach Ollama from outside Docker, add a `ports:` entry in `docker-compose.yml` or use `docker compose exec ollama ...` directly.

### Useful commands

```bash
make up-ollama             # Start Ollama profile
make up-vllm               # Start vLLM profile
make up-litellm            # Start LiteLLM gateway
make down-local-llm        # Stop all local model containers
make logs-local-llm        # Tail logs from all local model containers
make pull-local-model      # Pull OLLAMA_MODEL inside running Ollama container
make benchmark-local-model # Run quality benchmark suites (requires running API)
```

### GPU pass-through (vLLM)

To enable GPU access for vLLM, uncomment the `reservations.devices` block in `docker-compose.yml` under the `vllm` service and set `VLLM_GPU_COUNT` in your `.env`. The host must have the NVIDIA Container Toolkit installed.

### LiteLLM gateway

`infra/litellm/config.yaml` is mounted read-only into the LiteLLM container. It defines model routes for Ollama and vLLM using internal Docker hostnames. To add routes, edit that file and restart:

```bash
docker compose --profile litellm restart litellm
```

Never store real API keys in `config.yaml`. Use environment-variable references (`os.environ/MY_VAR`) or the `LITELLM_MASTER_KEY` env var instead.

---

## Model profiles

Model profiles (F220) allow per-task provider and model configuration. They take precedence over env defaults and are set via the admin UI at `/admin/model-profiles` or the API.

### Task types

| Task type | Default use | Notes |
|---|---|---|
| `chat` | Question answering in ChatPage | Most critical — warm path |
| `summarization` | Document summary generation | Can tolerate higher latency |
| `comparison` | Side-by-side run comparison | Requires `json_mode=true` |
| `embeddings` | Query and ingestion embeddings | Affects vector dimension — see [FAQ](#faq) |
| `evaluations` | RAGAS evaluation scoring | Requires `json_mode=true` |
| `agentic` | Agent run generation | Experimental |

### Configuration precedence

```
env_default  →  org_profile  →  request_override (requires feature flag)
(lowest)                         (highest)
```

The admin UI shows the resolved effective policy for all tasks at `GET /model-profiles/effective`.

### Setting a local model profile via API

```bash
curl -X PUT http://localhost:8000/api/v1/model-profiles/chat \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "provider_type": "local",
    "base_model": "llama3.2",
    "context_window": 8192,
    "max_tokens": 1024,
    "temperature": 0.1,
    "json_mode": false,
    "streaming": false
  }'
```

The API validates the profile before persisting. Policy violations (e.g. `local_llm_disabled` when `FEATURE_ENABLE_LOCAL_LLM_PROFILES=false`) return 422 with details.

---

## Provider routing and fallback

When a model profile is set with `fallback_provider_key`, and `FEATURE_ENABLE_PROVIDER_FALLBACK=true`, the system will retry on the fallback provider if the primary fails.

### Fallback behavior

- Fallback triggers on **transient errors only**: timeout, service unavailable, quota exceeded, internal server error.
- **Permanent errors do not fall back** (e.g. invalid API key, model not found, 400 Bad Request).
- Fallback uses the fallback provider's own configured model — not the primary's model name.
- When fallback is used, a warning banner is shown to the user in ChatPage.
- The `fallback_used`, `fallback_from`, and `fallback_to` fields appear in the debug panel (admin only) and in Langfuse traces.

### Disabling fallback for privacy

If your deployment must never send document context to a cloud provider, set:

```env
FEATURE_ENABLE_PROVIDER_FALLBACK=false
```

Or use governance controls (see [Security and privacy](#security-and-privacy)) to enforce `local_only_mode`.

---

## Security and privacy

### Cloud fallback is a privacy boundary

When `FEATURE_ENABLE_PROVIDER_FALLBACK=true` and a cloud provider is configured as fallback, the full RAG prompt — including retrieved private document chunks — is sent to the cloud provider on fallback. **This must be explicitly approved before enabling in production.**

The governance settings (admin only, at `PATCH /api/v1/admin/governance`) require acknowledgment (`cloud_fallback_warning_acknowledged: true`) before the flag can be saved.

### Governance controls

All governance settings are available in the admin UI under **Settings → Provider Security**.

| Setting | Effect |
|---|---|
| `local_only_mode` | When `true`, any profile configured with a cloud provider key is blocked by `check_provider_governance()`. Cloud fallback is also blocked regardless of other settings. |
| `cloud_fallback_allowed` | When `false`, fallback to cloud is blocked even if `FEATURE_ENABLE_PROVIDER_FALLBACK=true`. |
| `allowed_provider_profiles` | Allowlist of provider profile keys. If non-empty, only listed profiles are permitted. |
| `admin_only_model_selection` | When `true` (default), only admins and owners can change model profiles. |
| `retention_warning_acknowledged` | Must be `true` before enabling `cloud_fallback_allowed`. Saved to database. |

### Local provider security

Local model endpoints and their logs are sensitive production infrastructure:

- Run local model services **inside the internal Docker network** — do not bind host ports in production.
- Model logs may contain prompt text and retrieved document context. Restrict access to these logs as you would any production secret.
- Rotate `LITELLM_MASTER_KEY` before sharing configuration with team members. Never commit real keys.
- If `LOCAL_LLM_API_KEY` is required by your gateway, inject it as an env var — never store it in source control.
- Treat `VLLM_HF_TOKEN` as a secret; it grants access to gated HuggingFace repositories.

### Test-only stub provider

`ci/stubs/llm_stub.py` is a deterministic, OpenAI-compatible stub used only by the
integration e2e suite and the load harness. It is not a model and must never be used in
staging or production. The overlay `deploy/compose/docker-compose.integration-stub.yml`
wires it in through the same local-provider settings described above:
`LLM_DEFAULT_PROVIDER=local`, `EMBEDDING_DEFAULT_PROVIDER=local`, and
`LOCAL_LLM_BASE_URL`/`LOCAL_EMBEDDING_BASE_URL`/`OPENAI_BASE_URL=http://llm-stub:8080/v1`.
Embeddings are feature-hashed and L2-normalised, with `STUB_EMBEDDING_DIM` dimensions (default
1536, which must equal `QDRANT_VECTOR_SIZE`). Answer prompts get JSON that cites the first
allowed `chunk_id`, or the not-found answer when there is none. Rerank prompts get the identity
ranking. `STUB_LLM_LATENCY_MS` and `STUB_LLM_LATENCY_JITTER_MS` add a delay for load tests. The
stub never logs request bodies. The default provider governance policy allows `local`, so
`check_provider_governance()` passes with `ENVIRONMENT=test`.

### Provider audit trail

Every model profile change is recorded in `org_model_profile_change_log` (immutable). Provider test connections (from the diagnostics page) are recorded in audit events. Governance policy changes are also audited.

---

## Admin diagnostics

The model diagnostics page (`/admin/model-diagnostics`) shows per-provider health cards and capability badges. Use the **Test connection** button to probe each configured provider without sending user data.

```
GET /api/v1/admin/model-diagnostics
Authorization: Bearer <admin token>
```

The test-connection probe is rate-limited and only sends safe, static payloads — no document content or user prompts are used.

---

## Evaluation and release gates

Before promoting a local model to default, run the benchmark suites to compare quality against the cloud baseline.

### Benchmark suites

| Suite ID | What it tests |
|---|---|
| `qa_basic` | General question answering, retrieval hit rate, relevance |
| `not_found` | Not-found detection rate (when no grounding exists) |
| `citation_strictness` | Citation accuracy and faithfulness |
| `multilingual` | Cross-language retrieval and answer quality |
| `long_context` | Behaviour with large documents / long prompts |
| `prompt_injection` | Robustness to adversarial inputs in documents |

### Release gate thresholds

| Metric | Minimum / Maximum |
|---|---|
| `retrieval_hit_rate` | ≥ 0.70 |
| `citation_accuracy_score` | ≥ 0.75 |
| `faithfulness_score` | ≥ 0.70 |
| `answer_relevance_score` | ≥ 0.70 |
| `not_found_rate` | ≤ 0.20 |
| `invalid_json_rate` | ≤ 0.05 |
| `timeout_rate` | ≤ 0.10 |
| `fallback_frequency` | ≤ 0.15 |

The cloud baseline profile is **never** evaluated against release gates — only local and fallback profiles are checked.

### Running benchmarks

```bash
# Via make (requires running API and exported env vars)
export RUDIX_API_BASE_URL=http://localhost:8000/api/v1
export RUDIX_API_TOKEN=<admin token>
make benchmark-local-model
```

Exit codes: `0` = all gates pass, `1` = one or more gates fail, `2` = API error.

The comparison report is also available from the admin UI at the **Evaluations → Model Profile Comparison** panel.

### Triggering individual suite runs via API

```bash
curl -X POST http://localhost:8000/api/v1/evaluations/benchmark-suites/qa_basic/run \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"provider_profile": "local_profile"}'
```

---

## Provider observability

The admin observability page (`/admin/observability`) includes a **Provider Health** section showing per-provider cards with:

- Health badge (healthy / degraded / unavailable)
- Average and p95 latency
- Error rate, timeout rate, fallback frequency
- SLO suggestions when thresholds are exceeded

```
GET /api/v1/admin/provider-observability?start_date=2026-06-01&end_date=2026-06-14
Authorization: Bearer <admin token>
```

SLO suggestion triggers:

| Signal | Threshold |
|---|---|
| Failure rate | > 5% |
| Timeout rate | > 2% |
| Fallback frequency | > 10% |
| Average latency | > 5 s |
| p95 latency | > 10 s |

---

## Rollout checklist

Follow this sequence when introducing local models to an environment.

### Phase 1 — Read-only diagnostics

- [ ] Start the local model container (`make up-ollama` / `make up-vllm` / `make up-litellm`)
- [ ] Pull a model (`make pull-local-model`)
- [ ] Verify startup probe in API logs: `INFO: local LLM reachable`
- [ ] Open `/admin/model-diagnostics` and run **Test connection** for the local provider
- [ ] Confirm provider card shows correct model name and response latency
- [ ] Review governance settings at `/admin/settings` → Provider Security — confirm `local_only_mode` and `cloud_fallback_allowed` match your policy

### Phase 2 — Run evaluations

- [ ] Ensure `FEATURE_ENABLE_LOCAL_LLM_PROFILES=true` in `.env`
- [ ] Set `local` profile for the `chat` task type via model profiles API or admin UI
- [ ] Trigger benchmark suites: `make benchmark-local-model`
- [ ] Review the Model Profile Comparison panel — verify all release gates pass
- [ ] Pay special attention to `invalid_json_rate` (set `LOCAL_LLM_JSON_MODE_ENABLED=false` for Ollama if non-zero)
- [ ] Check `timeout_rate` — increase `LOCAL_LLM_TIMEOUT_SECONDS` if needed

### Phase 3 — Enable for internal org

- [ ] In the admin UI, set `admin_only_model_selection=true` so only admins can switch profiles
- [ ] Create or update the `chat` model profile for your internal org with `provider_type=local`
- [ ] Run a set of representative chat queries through the UI — observe confidence scores and citations
- [ ] Watch `/admin/provider-observability` for latency and error rates
- [ ] Check Langfuse (if enabled) for fallback_used flags and provider spans

### Phase 4 — Monitor and validate

- [ ] Monitor for 24 hours (or a representative traffic sample) using the observability dashboard
- [ ] Confirm error rate < 5%, timeout rate < 2%, fallback frequency < 10% (or 0% if `FEATURE_ENABLE_PROVIDER_FALLBACK=false`)
- [ ] Compare confidence scores and not_found rates against the cloud baseline period
- [ ] Review any SLO suggestions that appear on provider cards
- [ ] Verify model logs are not accessible from outside the Docker network

### Phase 5 — Promote to default

- [ ] Set `LLM_DEFAULT_PROVIDER=local` in production `.env`
- [ ] Restart API and worker with `docker compose restart api worker`
- [ ] Confirm startup probe logs show local provider reachable
- [ ] Re-run benchmark suites against production env
- [ ] Update on-call runbook with local provider details and contact for GPU infra

---

## Runbooks

### Provider unavailable

**Symptoms:** API returns 503 or chat returns an error banner. Startup log shows `WARNING: local LLM not reachable`. Provider health card shows `unavailable`.

**Steps:**
1. Check container status: `make ps` — verify the local model service is running.
2. Check logs: `make logs-local-llm` — look for OOM kills, port conflicts, or model load errors.
3. Test connectivity from inside the API container:
   ```bash
   docker compose exec api curl -sf http://ollama:11434/v1/models
   ```
4. Verify `LOCAL_LLM_BASE_URL` in `.env` matches the container's internal hostname and port.
5. If the container OOM-killed, increase `OLLAMA_MEMORY_LIMIT` / `VLLM_MEMORY_LIMIT` in `.env` and restart.
6. If provider cannot be recovered, temporarily set `LLM_DEFAULT_PROVIDER=openai` and restart to restore service.

### Model too slow / timeouts

**Symptoms:** Answers eventually appear but timeout errors appear in logs. `timeout_rate` rises on the observability dashboard. Users see delayed responses.

**Steps:**
1. Check model size vs. available memory. Quantized models (e.g. `llama3.2:3b` instead of `llama3.2:70b`) are significantly faster.
2. Increase `LOCAL_LLM_TIMEOUT_SECONDS` in `.env` (max 300) and restart API.
3. Check if GPU pass-through is configured for vLLM — CPU inference is 10–50x slower than GPU.
4. For Ollama, pull a smaller variant: set `OLLAMA_MODEL=llama3.2:1b` and `make pull-local-model`.
5. If using LiteLLM, check the gateway logs for upstream latency (`make logs-local-llm`).
6. Consider increasing `context_window` in the model profile if long prompts are being truncated and retried.

### Invalid JSON responses

**Symptoms:** Evaluation metrics show high `invalid_json_rate`. Answer parsing errors in API logs. Citations missing from some answers.

**Steps:**
1. Set `LOCAL_LLM_JSON_MODE_ENABLED=false` in `.env`. Ollama and many local providers do not support `response_format=json_object`. Rudix's prompt already requests JSON output — the API-level parameter is not needed.
2. Restart API: `docker compose restart api`.
3. Re-run the `qa_basic` and `citation_strictness` benchmark suites to verify the rate drops.
4. If rate remains high, consider switching to a model with stronger instruction following (e.g. `llama3.2` over smaller variants, or `mistral-7b-instruct`).
5. For the `evaluations` and `comparison` task types, `json_mode=true` is **required** by policy — these tasks always need a model that supports structured output. Keep a cloud or capable local model for these tasks if your primary model does not support it.

### Embedding dimension mismatch

**Symptoms:** Ingestion or query fails with a vector dimension error. Qdrant returns 400. New documents index but are not retrieved.

**Cause:** The embedding model was changed after documents were already indexed. The existing vectors in Qdrant use a different dimension than the new model produces.

**Steps:**
1. Identify the old and new embedding dimensions by checking `LOCAL_EMBEDDING_MODEL` before and after the change.
2. **Do not mix models** — all documents in a collection must use the same embedding dimension.
3. To switch embedding models safely:
   a. Delete the existing Qdrant collection (or rename it).
   b. Re-index all documents: trigger a full reindex via the admin API or worker task.
   c. Confirm the new dimension in the Qdrant collection settings before re-enabling chat.
4. If you need to keep old embeddings temporarily, configure a second Qdrant collection and route new ingestion there while the reindex completes.
5. After switching, update monitoring to alert on dimension mismatch errors (look for `Qdrant 400` in structured logs).

### Fallback disabled / CloudFallbackDisabledError

**Symptoms:** Chat returns an error when the local provider fails and `FEATURE_ENABLE_PROVIDER_FALLBACK=false`. Logs show `CloudFallbackDisabledError`.

**Steps:**
1. This is the expected behavior when fallback is intentionally disabled for privacy.
2. To restore service, either:
   - Fix the local provider (see [Provider unavailable](#provider-unavailable) runbook), or
   - Temporarily set `LLM_DEFAULT_PROVIDER=openai` and restart (this routes all requests to cloud — review privacy implications first), or
   - Enable fallback: set `FEATURE_ENABLE_PROVIDER_FALLBACK=true`, acknowledge the cloud fallback warning in governance settings, and restart.
3. If `local_only_mode=true` in governance, fallback cannot be enabled without an admin governance change. Contact your security team before changing this setting in production.

### Re-index required

**Symptoms:** Vector search quality degrades after an embedding model change. Retrieval hit rate drops in benchmarks. Documents uploaded before the change return poor results.

**Steps:**
1. Confirm the current `LOCAL_EMBEDDING_MODEL` value: `GET /api/v1/admin/model-profiles/embeddings`.
2. Trigger a full reindex from the admin worker task or via the admin API. This re-embeds all existing document chunks using the current model.
3. Monitor the reindex task in the failed jobs dashboard (`/admin/failed-jobs`) for errors.
4. After reindex completes, run the `qa_basic` benchmark suite to confirm retrieval hit rate recovers.
5. Avoid changing embedding models on a live production system during peak hours — schedule reindex during low-traffic windows.

---

## FAQ

### What is the difference between local generation and local embeddings?

**Local generation** (`LLM_DEFAULT_PROVIDER=local`) routes the final answer-generation step to a local model. This is what users interact with directly — the quality and style of answers changes when you switch generation models.

**Local embeddings** (`EMBEDDING_DEFAULT_PROVIDER=local`) routes the embedding step to a local model. This affects how documents and queries are represented as vectors. Switching embedding models requires a full reindex of all documents because existing vectors in Qdrant become incompatible.

You can run generation locally and embeddings on OpenAI (or vice versa). The two providers are configured independently.

### What happens to existing vectors if I change the embedding model?

Existing Qdrant vectors become invalid because the new model produces embeddings in a different dimensional space. Cosine similarity comparisons between old and new vectors are meaningless, so retrieval will degrade silently — documents indexed with the old model will not match queries embedded with the new model.

Always plan a full reindex when switching embedding models. The reindex process re-embeds every document chunk using the new model. Do not enable the new embedding model in production until the reindex is complete.

### Does cloud fallback transmit private document content to an external provider?

Yes. When cloud fallback triggers, the full RAG prompt is sent to the cloud provider. This prompt includes the retrieved document chunks — the private content you chose to keep on-premises.

Before enabling `FEATURE_ENABLE_PROVIDER_FALLBACK=true` with a cloud fallback key:
- Review your data privacy requirements and legal obligations.
- Get explicit approval from your security and compliance teams.
- Acknowledge the risk in the governance settings (`retention_warning_acknowledged: true`, `cloud_fallback_allowed: true`).
- Consider setting `local_only_mode=true` in governance to make it impossible to accidentally route to cloud.

If you cannot accept any risk of cloud transmission, disable fallback entirely (`FEATURE_ENABLE_PROVIDER_FALLBACK=false`) and monitor the local provider's availability proactively.

### What are the GPU and memory requirements?

Requirements depend on the model you choose:

| Model | Minimum RAM | Recommended RAM | GPU |
|---|---|---|---|
| `llama3.2:1b` | 2 GB | 4 GB | Optional (CPU works) |
| `llama3.2` (3B) | 4 GB | 8 GB | Strongly recommended |
| `llama3.2:70b` | 40 GB | 80 GB | Required (A100 or equivalent) |
| `mistral-7b` | 8 GB | 16 GB | Strongly recommended |
| Embedding models | 1–4 GB | 4 GB | Optional |

For CPU-only inference, expect 5–60 seconds per answer depending on model size and prompt length. GPU inference is typically 10–50x faster.

For production use, GPU-based inference is strongly recommended. For vLLM, uncomment the `reservations.devices` block in `docker-compose.yml` and ensure the NVIDIA Container Toolkit is installed on the host.

### Can I use a remote OpenAI-compatible API that is not running on this server?

Yes. Set `LOCAL_LLM_BASE_URL` to any reachable OpenAI-compatible endpoint — it does not have to be on the same host. The `local` provider kind is a naming convention, not a network locality constraint.

For example, to use a privately hosted vLLM cluster:

```env
LLM_DEFAULT_PROVIDER=local
LOCAL_LLM_BASE_URL=https://vllm.internal.yourcompany.com/v1
LOCAL_LLM_API_KEY=your-gateway-key
LOCAL_LLM_MODEL=meta-llama/Llama-3.1-8B-Instruct
LOCAL_LLM_PROVIDER_KIND=vllm
```

Treat the `LOCAL_LLM_API_KEY` as a production secret — rotate it regularly and never commit it to version control.
