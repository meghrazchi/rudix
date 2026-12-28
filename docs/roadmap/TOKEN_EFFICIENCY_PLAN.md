# Token efficiency

Status: implemented on `perf/token-efficiency`. The numbers below are offline token counts
with canned model answers. They say how many tokens and calls a configuration costs. They say
nothing about answer quality: no real model was called, and no accuracy claim is made here.

## Why the 1.2.0 savings did not reach users

1. Every switch that saves tokens defaults to off, waiting for an evaluation run that never
   happened (`V1_2_0_ROLLOUT.md`), and only an operator could turn one on, one by one.
   `.env.example` also wrote the old value of each switch into every copied `.env`.
2. The LLM listwise reranker (default) pays for calls whose result a provider that enforces
   `max_tokens` makes useless. Its output cap is `max(64, 8 x batch)` tokens, but it must return
   scores keyed by chunk UUID. With five or more candidates in a batch the shortest valid answer
   is longer than the cap, the cut JSON is rejected, and the vector order is used. A server that
   ignores the cap returns usable scores.
3. The cache-friendly prompt layout (R12-04) repeats only about 416 tokens
   from question to question. OpenAI caches prefixes of 1024 tokens or more, so nothing is reused.
4. Agent runs send every tool result again on each step, with debug blocks and `null` fields,
   and marked only the system message as cacheable.
5. Graph extraction sends a document's text twice (entities, then relations), and relation
   calls include chunks that cannot hold a relation.
6. Identical questions asked at the same moment were each answered by the model.

## How it was measured

`cd backend && make token-accounting` (`tests/test_token_budget.py`) runs the real
`ChatPipeline`, `AgentRuntime` tool loop, and extraction services with a counting provider.

- Corpus: 5 synthetic documents, 4 chunks each, about 700 tokens per chunk, no duplicates.
  Chat: 3 questions, reranking requested. Agent: one run with 6 tool calls. Graph: one
  20-chunk document. Long answer: the chat questions with strict verification and an answer
  of 40 claims (about 780 tokens).
- Tokenizer `cl100k_base`; another model gives other absolute numbers. Embedding tokens are not
  counted. The context boundary counts at a fixed length, and the verifier's random sample is off.
- Answers are canned, so output tokens show the format's size only. Outputs are cut at
  `max_tokens`, as a provider does ("cut" column). The budget test
  fails on any cut output other than the default rerank of item 2 above.
- "Written" counts the marked input no earlier call marked; "unread" the part of it written by
  the last agent call.
- "Before" is the same harness on the service code of `902c27cc`.

## Results

Input tokens and model calls (output tokens are in `tests/fixtures/token_accounting`).

| Per question (chat) | Calls | Input |
|---|---|---|
| Before, defaults | 2.0 | 6502 |
| After, `standard` (default) | 2.0 | 6514 |
| After, `balanced` or `economy` | 1.0 | 3461 |
| After, `balanced` with `RERANK_COMPACT_PROMPT_ENABLED` | 2.0 | 5781 |
| Before, rewrite + conflict + verifier on | 5.0 | 10223 |
| After, same, `standard` | 5.0 | 10238 |
| After, same, `balanced` or `economy` | 2.7 | 4836 |

`standard` saves no chat tokens: it sends what it sent before. The small difference is the
random boundary, which the "before" run did not count at a fixed length; the same holds for the
agent and graph defaults below. `balanced` and `economy` send no rerank call.

| Per question, long answer, strict | Calls | Input | Output | Of it, verifier |
|---|---|---|---|---|
| After, `standard` (default) | 3.0 | 9513 | 3469 | 2551 |
| After, `balanced` or `economy` | 2.0 | 6522 | 3334 | 2551 |

| Per agent run | Calls | Input | Read behind a breakpoint | Written | Unread |
|---|---|---|---|---|---|
| Before, defaults | 8.0 | 30246 | 0 | 0 | 0 |
| After, `standard` (default) | 8.0 | 30304 | 8231 | 5269 | 1247 |
| After, `balanced` | 8.0 | 23704 | 6119 | 3911 | 1206 |
| After, `economy` | 8.0 | 20484 | 4056 | 2999 | 161 |

The last three columns move by about 2 percent between runs (random ids in the history).

"Unread" is the cost of the breakpoint on a run's last call. The last call the step budget
allows is not marked. A run that ends because the model asks for no more tools cannot be
known in advance, so its last write is paid and never read: 1247 of 5269 written tokens here.
A provider that charges extra for a cache write charges that extra on them.

| Per extraction of a 20-chunk document | Calls | Input |
|---|---|---|
| Before | 4.0 | 26149 |
| After, `standard` (default) | 4.0 | 26134 |
| After, `balanced` | 3.0 | 19502 |
| After, `economy` | 2.0 | 13208 |

The "before" figure was the mean of two extractions with random boundaries.

Each switch alone:

| Switch | Calls | Input | Compared with |
|---|---|---|---|
| `CHAT_LEAN_PROMPT_ENABLED` | 2.0 | 5966 | 6514 |
| `PROMPT_CACHE_LAYOUT_ENABLED` | 2.0 | 6698 | 6514 |
| `CHAT_NEAR_DUPLICATE_COLLAPSE_ENABLED` | 2.0 | 6514 | 6514 (corpus has no duplicates) |
| `RERANK_COMPACT_PROMPT_ENABLED` | 2.0 | 6349 | 6514 (reranking then works behind a cap) |
| `RERANK_SKIP_IMPOSSIBLE_OUTPUT_ENABLED` | 1.0 | 4009 | 6514 (no reranking) |
| `CHAT_ADAPTIVE_REWRITE_ENABLED` | 4.7 | 10144 | 10238 |
| `CHAT_ADAPTIVE_VERIFIER_ENABLED` | 4.0 | 7983 | 10238 |
| `CHAT_ADAPTIVE_CONFLICT_ENABLED` | 5.0 | 10238 | 10238 (sources disagree on numbers) |
| `CHAT_PARENT_CONTEXT_DEDUPE_ENABLED` | 2.0 | 3984 | 4481 (parent expansion on) |
| `AGENT_LEAN_TOOL_RESULTS_ENABLED` | 8.0 | 24571 | 30304 |
| `AGENT_HISTORY_KEEP_RECENT_RESULTS=2` | 8.0 | 24552 | 30304 |
| `GRAPH_EXTRACTION_SKIP_UNLINKABLE_CHUNKS` | 3.0 | 19502 | 26134 |
| `GRAPH_EXTRACTION_COMBINED_ENABLED` | 2.0 | 13208 | 26134 |

The graph figures follow the canned extraction (every second chunk names two entities); a
real document saves more or less. The single flight and wall-clock latency are not visible in
this harness. Fewer calls in sequence should shorten a question, but no latency was measured.

### Sentence sources (later)

The rule for source markers (`CHAT_SENTENCE_SOURCES_ENABLED`, default on; docs/03, "Sentence
sources") adds input to the answer call, once per question and per final answer of an agent run:
4009 to 4088 tokens with the default prompt (+2.0%), 3461 to 3531 with the lean prompt. Each
marker adds about 4 output tokens. The recorded budget in `tests/fixtures/token_accounting` was
raised by this amount. It is also lower where an enforced output cap cuts the rerank call,
because the cut is now remembered after the first question; the tables above show the state
before both changes.

## Decisions

- On by default because the prompts and answers stay the same: the single flight and the agent
  history breakpoint. They and strict mode without a verdict (below) are the only differences
  between `standard` and the release before.
- `RERANK_SKIP_IMPOSSIBLE_OUTPUT_ENABLED` is off by default. It was on at first and failed
  the accuracy smoke gate: on a server that ignores the output cap it removes a working rerank.
  `balanced` and `economy` turn it on, so on such a server they lose reranking.
- **Owner decision:** what to do about the default reranker; see the next section.
- One setting, `TOKEN_PROFILE`, over the existing switches, with an organization override.
  `standard` stays the default. An explicit deployment value wins over any profile.
- Left out of the profiles: the prompt cache layout (184 more tokens per question, nothing cacheable), the
  compact rerank prompt (2320 more tokens per question than `balanced` alone), the near-duplicate collapse (runs before selection, so
  freed places are filled by other chunks).
- The single flight is per process: no lock to expire or clean up. A follower waits at most
  `CHAT_ANSWER_SINGLE_FLIGHT_WAIT_SECONDS` (5) and a quarter of its remaining deadline; the
  leader releases it once its answer cannot be cached. Shorter than many generations: such
  questions are then answered twice, which costs tokens but never the follower's deadline.
- A verifier without a usable verdict withholds the answer in strict mode (also when the call
  fails) and is recorded as a degraded verification in standard mode.
- The single flight works in the API only. Celery workers do not open the cache Redis, so there
  it does nothing, and each agent run, extraction, or evaluation question reads the
  organization's profile from the database once: accepted.
- `CHAT_ANSWER_MAX_OUTPUT_TOKENS` in `economy` (2048) can cut a longer answer, which then goes
  to the repair path. The long-answer case stays below it.
- `RERANK_DEFAULT_CANDIDATE_CHARS` in `economy` only matters when a rerank call is really sent.

## Evidence: the default reranker behind an enforced output cap

`tests/test_accuracy_smoke_capped.py` runs the 24 questions of the accuracy smoke set twice: with
the gate's fake model, which ignores `max_tokens`, and with the same model behind a provider that
cuts its output there. Offline and rule-based: it shows what the pipeline does, not how a real
model answers. Limits: `not_found_rate` at most 0.20; four questions should be refused.

| Setting | Provider | Rerank calls (cut) | `not_found_rate` | Wrong refusals | Gate |
|---|---|---|---|---|---|
| default | ignores the cap | 23 (0) | 0.1667 | 0 | pass |
| default | enforces the cap | 1 (1), before the cut was remembered 23 (23) | 0.2917 | 3 | fail |
| `RERANK_SKIP_IMPOSSIBLE_OUTPUT_ENABLED` | either | 0 | 0.2917 | 3 | fail |
| `RERANK_COMPACT_PROMPT_ENABLED` | either | 23 (0) | 0.1667 | 0 | pass |
| `balanced` or `economy` | either | 0 | 0.2917 | 3 | fail |
| `balanced` or `economy`, compact prompt | enforces the cap | 23 (0) | 0.1667 | 0 | pass |

Retrieval hit rate, citation accuracy, and refusal accuracy are 1.0 in every row. In the profile rows the lean prompt is held back:
the rule-based model cannot read its layout, so the smoke set says nothing about that switch.

- A provider that enforces the cap gives the degraded result today, with the default settings.
  It is paid for once per hour, process and organization; then the reranker remembers the cut
  (docs/03, "Token profiles"). The skip gives the same result without the first call.
- The compact prompt repairs it, and costs less than the default (6349 against 6514 tokens).
- **Recommendation:** evaluate `RERANK_COMPACT_PROMPT_ENABLED` with a real model first, as the
  default and in the profiles in place of the skip. A dedicated reranker (R12-03) is the other way.

## From the question to the first word

`scripts/question_path_benchmark.py` (docs/12). Assumed times: statement 1 ms, embedding 180,
vector search 15, keyword search 20, rerank call 900, first token 600, 10 ms per word, 90 words.
Medians of three rounds, before and after in turn, on a machine that other work was using:

| | | first word | full answer | database queries (before the first word) | prompt tokens |
|---|---|---|---|---|---|
| Provider enforces the output cap, question with a code | before | 1769 ms | 2755 ms | 51 (27) | 1839 |
| | after | 893 ms | 1908 ms | 50 (26) | 1206 |
| Same, plain question | before | 1767 ms | 2740 ms | 51 (27) | 3964 |
| | after | 914 ms | 1905 ms | 50 (26) | 2267 |
| Provider ignores the cap | before and after | about 1800 ms, no difference | about 2830 ms | 51, 50 | the same |

The first question of a process and organization still waits for the cut call (about 1830 ms). The
stand-in for the keyword search sends no SQL: with PostgreSQL each code adds one query, next to
the embedding call. A question that meets replaced files needs about 9 queries and one vector
search more.


Passages in the prompt, for 47 answerable questions with other words, codes and files than those
used while developing, asked once at the end:

| Stand-in for the embedding model | | all needed passages | replaced file used | prompt tokens |
|---|---|---|---|---|
| tells codes apart | before | 0.87 | 0.15 | 3011 |
| | after | 1.00 | 0 | 1874 |
| does not tell codes apart | before | 0.26 | 0.13 | 3019 |
| | after | 1.00 | 0 | 1925 |

- By kind, with the second stand-in: code in a list 0.33 to 1.00, code of a file 0.17 to 1.00, two
  files 0.00 to 1.00, replaced files 0.00 to 1.00, plain questions in four languages 1.00 both.
- No passage of the other organization in any run.
- A real embedding model lies between the two stand-ins. The generated files are regular, so 1.00
  says that these cases work, not that every question is answered. For replaced files, the marks
  and links were set as an administrator does it, and no file relations were built, which can also
  swap a replaced file (docs/03, "Relations between files in the context").
- "Not found" was not measured: the stand-in for the answer model never refuses. The refusal
  rules did not change, and the accuracy smoke set gives the same refusals as before.
- Prompt tokens fall because the cut rerank calls are gone; the answer prompt is about as long.
- Where the provider ignores the cap, reranking works and is still waited for (900 ms here).
  Skipping it when the order is clear (`RERANK_LLM_EARLY_EXIT_SCORE_GAP`) stays off: whether that
  loses quality needs a real model.

## Rejected

- Starting the embedding before the access checks: it saves a few milliseconds and would hold a
  provider call next to an open database session.
- Keyword search beside the embedding for every question in hybrid mode: about 5 ms.
- Sharing permission reads between the stages: about 1 ms each, and a withdrawn right would work
  longer.
- Adding the neighbours of each passage: no answer of the chunking benchmark is cut any more.
- Fixed or per-organization context boundary to gain cache hits: it would be guessable.
- Moving the static instructions of helper prompts into the system message: each is far below
  1024 tokens, so no provider would cache it.
- Semantic answer cache, chat history mode, structured output, and the exact token counter in
  the profiles: they change behaviour, not only cost, and stay separate switches.
- A graph extraction cache (built, then removed): Celery workers do not open the cache Redis, so
  it would never have been used where extraction runs, and it would have kept document text in
  Redis after the document was deleted.
- An output cap on helper calls (`CHAT_AUX_MAX_OUTPUT_TOKENS`, built, then removed): the verifier
  repeats the answer and lists each claim, so its output follows the answer. The long-answer
  verdict is 2551 tokens; the 2048 of `economy` would have cut it and lost the verdict. No
  call in the harness got cheaper from the cap.
- A Redis lock for the single flight across processes: expiry and crash handling for a rare gain.
- Merging conflict detection and verification into one call: they judge different inputs at
  different stages; the adaptive switches skip them instead.

## Still to evaluate with a real model

Nothing below was measured for accuracy: `balanced`, `economy`, and each of their switches
(`CHAT_LEAN_PROMPT_ENABLED`, `CHAT_ANSWER_MAX_OUTPUT_TOKENS`, `CHAT_ADAPTIVE_*_ENABLED`,
`CHAT_PARENT_CONTEXT_DEDUPE_ENABLED`,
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
- The organization choice has an API only; the admin page does not show it yet.
