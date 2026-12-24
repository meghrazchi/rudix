# Token efficiency

Status: implemented on `perf/token-efficiency`. The numbers below are offline token counts
with canned model answers. They say how many tokens and calls a configuration costs. They say
nothing about answer quality: no real model was called, and no accuracy claim is made here.

## Why the 1.2.0 savings did not reach users

1. Every switch that saves tokens defaults to off, waiting for an evaluation run that never
   happened (`V1_2_0_ROLLOUT.md`), and only an operator could turn one on, one by one.
   `.env.example` also wrote the old value of each switch into every copied `.env`.
2. The LLM listwise reranker (default) paid for calls whose result was always thrown away.
   Its output cap is `max(64, 8 x batch)` tokens, but it must return scores keyed by chunk UUID.
   With five or more candidates in a batch the shortest valid answer is longer than the cap, the
   cut JSON is rejected, and the vector order is used.
3. The cache-friendly prompt layout (R12-04) repeats only about 416 tokens
   from question to question. OpenAI caches prefixes of 1024 tokens or more, so nothing is reused.
4. Agent runs send every tool result again on each step, with debug blocks and `null` fields,
   and marked only the system message as cacheable.
5. Graph extraction sends a document's text twice (entities, then relations), relation calls
   include chunks that cannot hold a relation, and a reprocessed document is sent again whole.
6. Helper calls (rewrite, conflict, verifier, refiner) had no output cap.
7. Identical questions asked at the same moment were each answered by the model.

## How it was measured

`cd backend && make token-accounting` (`tests/test_token_budget.py`) runs the real
`ChatPipeline`, `AgentRuntime` tool loop, and extraction services with a counting provider.

- Corpus: 5 synthetic documents, 4 chunks each, about 700 tokens per chunk, no duplicates.
  Chat: 3 questions, reranking requested. Agent: one run with 6 tool calls. Graph: one
  20-chunk document extracted twice, the second time with its last chunk changed.
- Tokenizer `cl100k_base`; another model gives other absolute numbers. Embedding tokens are not
  counted. The context boundary counts at a fixed length, and the verifier's random sample is off.
- Answers are canned, so output tokens show the format's size only. Outputs are cut at
  `max_tokens`, as a provider does ("cut" column).
- "Before" is the same harness on the service code of `902c27cc`.

## Results

Input tokens and model calls (output tokens are in `tests/fixtures/token_accounting`).

| Per question (chat) | Calls | Input |
|---|---|---|
| Before, defaults | 2.0 | 6502 |
| After, `standard` (default) | 1.0 | 4009 |
| After, `balanced` or `economy` | 1.0 | 3461 |
| Before, rewrite + conflict + verifier on | 5.0 | 10223 |
| After, same, `standard` | 4.0 | 7733 |
| After, same, `balanced` or `economy` | 2.7 | 4836 |

| Per agent run | Calls | Input | Input behind a repeated breakpoint |
|---|---|---|---|
| Before, defaults | 8.0 | 30246 | 0 |
| After, `standard` (default) | 8.0 | 30304 | 8195 |
| After, `balanced` | 8.0 | 23704 | 6137 |
| After, `economy` | 8.0 | 20484 | 4074 |

The before and after default of the agent send the same content; the difference is the random
boundary, which the "before" run did not count at a fixed length.

| Per extraction of a 20-chunk document (mean of first and repeat) | Calls | Input |
|---|---|---|
| Before, and after with `standard` | 4.0 | 26149, 26138 |
| After, `balanced` | 2.0 | 12978 |
| After, `economy` | 1.5 | 9904 |

Each switch alone:

| Switch | Calls | Input | Compared with |
|---|---|---|---|
| `CHAT_LEAN_PROMPT_ENABLED` | 1.0 | 3461 | 4009 |
| `PROMPT_CACHE_LAYOUT_ENABLED` | 1.0 | 4122 | 4009 |
| `CHAT_NEAR_DUPLICATE_COLLAPSE_ENABLED` | 1.0 | 4009 | 4009 (corpus has no duplicates) |
| `RERANK_COMPACT_PROMPT_ENABLED` | 2.0 | 6349 | 4009 (reranking then works) |
| `CHAT_ADAPTIVE_REWRITE_ENABLED` | 3.7 | 7639 | 7733 |
| `CHAT_ADAPTIVE_VERIFIER_ENABLED` | 3.0 | 5478 | 7733 |
| `CHAT_ADAPTIVE_CONFLICT_ENABLED` | 4.0 | 7733 | 7733 (sources disagree on numbers) |
| `CHAT_PARENT_CONTEXT_DEDUPE_ENABLED` | 1.0 | 2674 | 3171 (parent expansion on) |
| `AGENT_LEAN_TOOL_RESULTS_ENABLED` | 8.0 | 24571 | 30304 |
| `AGENT_HISTORY_KEEP_RECENT_RESULTS=2` | 8.0 | 24552 | 30304 |
| `GRAPH_EXTRACTION_SKIP_UNLINKABLE_CHUNKS` | 3.0 | 19504 | 26138 |
| `GRAPH_EXTRACTION_CACHE_ENABLED` | 3.0 | 19596 | 26138 |
| `GRAPH_EXTRACTION_COMBINED_ENABLED` | 2.0 | 13210 | 26138 |

The graph figures follow the canned extraction (every second chunk names two entities) and a
change in the last batch; a real document saves more or less. The single flight, the output
caps, and wall-clock latency are not visible in this harness. Fewer calls in sequence should
shorten a question, but no latency was measured.

## Decisions

- On by default, same answer: skipping a rerank whose output cannot fit, the single flight, and
  the agent history breakpoint. The skip equals the old result for providers that honour
  `max_tokens`; a server that ignores it could return a full answer before, so set
  `RERANK_SKIP_IMPOSSIBLE_OUTPUT_ENABLED=false` there.
- **Owner decision:** reranking by the default LLM adapter has not worked for normal candidate
  counts. `RERANK_COMPACT_PROMPT_ENABLED=true` makes it work, for about 2300 more input tokens
  per question than skipping it, and may select other context. A dedicated reranker (R12-03)
  is the other way. Evaluate one of them, or accept vector order.
- One setting, `TOKEN_PROFILE`, over the existing switches, with an organization override.
  `standard` stays the default. An explicit deployment value wins over any profile.
- Left out of the profiles: the prompt cache layout (113 more tokens, nothing cacheable), the
  compact rerank prompt (costs tokens), the near-duplicate collapse (runs before selection, so
  freed places are filled by other chunks).
- The single flight is per process: no lock to expire or clean up. A follower waits at most
  `CHAT_ANSWER_SINGLE_FLIGHT_WAIT_SECONDS`; if the leader's answer is not cacheable, that wait
  is lost.
- `RERANK_DEFAULT_CANDIDATE_CHARS` in `economy` only matters when a rerank call is really sent.

## Rejected

- Fixed or per-organization context boundary to gain cache hits: it would be guessable.
- Moving the static instructions of helper prompts into the system message: each is far below
  1024 tokens, so no provider would cache it.
- Semantic answer cache, chat history mode, structured output, and the exact token counter in
  the profiles: they change behaviour, not only cost, and stay separate switches.
- A Redis lock for the single flight across processes: expiry and crash handling for a rare gain.
- Merging conflict detection and verification into one call: they judge different inputs at
  different stages; the adaptive switches skip them instead.

## Still to evaluate with a real model

Nothing below was measured for accuracy: `balanced`, `economy`, and each of their switches
(`CHAT_LEAN_PROMPT_ENABLED`, `CHAT_ANSWER_MAX_OUTPUT_TOKENS`, `CHAT_ADAPTIVE_*_ENABLED`,
`CHAT_PARENT_CONTEXT_DEDUPE_ENABLED`, `CHAT_AUX_MAX_OUTPUT_TOKENS`,
`RERANK_DEFAULT_CANDIDATE_CHARS`), and `RERANK_COMPACT_PROMPT_ENABLED`.

1. Record the baseline (also writes `V1_2_0_TOKEN_BASELINE.md`):

```bash
cd backend
RUDIX_API_BASE_URL=<api>/api/v1 RUDIX_API_TOKEN=<token> \
  python scripts/token_baseline_report.py --organization-id <uuid> \
    --questions tests/fixtures/accuracy_smoke/questions.json \
    --accuracy-report ../artifacts/accuracy-eval-report.json \
    --label "<model>, standard" --output ../docs/roadmap/V1_2_0_TOKEN_BASELINE.md
```

2. Run the evaluation set once per variant and compare with the `standard` run:

```bash
curl -X POST "$RUDIX_API_BASE_URL/evaluations/run" \
  -H "Authorization: Bearer $RUDIX_API_TOKEN" -H "Content-Type: application/json" \
  -d '{"evaluation_set_id": "<uuid>", "config": {"run_name": "token profile balanced",
       "rerank": true, "pipeline": "chat", "cache_mode": "cold",
       "setting_overrides": {"token_profile": "balanced"},
       "metric_options": {"faithfulness": true, "answer_relevance": true}}}'
```

   Repeat with `standard`, `economy`, `{"rerank_compact_prompt_enabled": true}`, and single
   switches if a profile fails. Accept a variant only if faithfulness, citation accuracy, and
   refusal accuracy pass the paired gate (`paired_accuracy_tolerance`, docs/12). A profile
   leaves explicit deployment values in place: run it where those lines are not set, and check
   `token_settings` in the question details.

The agent and graph switches have no evaluation set. `AGENT_LEAN_TOOL_RESULTS_ENABLED`,
`AGENT_HISTORY_KEEP_RECENT_RESULTS=2`, `GRAPH_EXTRACTION_SKIP_UNLINKABLE_CHUNKS`, and
`GRAPH_EXTRACTION_COMBINED_ENABLED` need a manual comparison on real runs and documents.

## Rollout, rollback, data

- Migration `20261224_0001` adds the nullable `org_model_provider_settings.token_profile` with a
  check constraint. Downgrade drops both; organizations fall back to `TOKEN_PROFILE`.
- Every change is undone by its setting. Answer cache keys contain the new settings, so stored
  answers miss once after the upgrade.
- `GRAPH_EXTRACTION_CACHE_ENABLED` keeps document-derived text in Redis for up to
  `GRAPH_EXTRACTION_CACHE_TTL_SECONDS` (docs/11).
- The organization choice has an API only; the admin page does not show it yet.
