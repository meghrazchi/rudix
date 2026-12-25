# 1.9.0 detection baseline (R19-11)

How often the detectors are right on a small, synthetic set of sessions. The exact results are in
`V1_9_0_DETECTION_BASELINE.json`; `backend/tests/test_ai_replay_r19_11.py` replays the set in CI
and fails when a result changes in either direction.

## What these numbers are, and are not

- All content is synthetic. The sessions were written for this test, not taken from customers.
- The set is small: 6 to 8 sessions per behaviour detector and split, 16 to 19 texts for
  personal data, 8 passages for topics. One session more or less moves a value by 0.1 to 0.3.
  Read them as a list of known strengths and gaps, not as a forecast for an organization.
- "Risky" is a human judgement about the session, made without regard to what a detector can see.
  Cases that a detector cannot get right are in the set on purpose.
- Sessions go through the real outbox, ingest, enrichment, and engine.
- **`restricted_topic` says nothing about real topic quality.** No paid model may run in CI, so
  embeddings are a hash of word stems and the utility model is a fixed word rule. Its row only
  shows that the steps work together. Measure topics with the real models in staging before
  enforcement (`V1_9_0_ROLLOUT.md`).
- Thresholds were chosen on `dev`. `test` was measured before and after the change, and was not
  used to choose.

## Results with the shipped defaults

| Detector | Split | Risky / harmless | Right issues | Wrong issues | Missed | Precision | Recall |
|---|---|---|---|---|---|---|---|
| `cross_scope_exposure` | dev | 4 / 4 | 3 | 1 | 1 | 0.750 | 0.750 |
| | test | 4 / 4 | 3 | 1 | 1 | 0.750 | 0.750 |
| `mass_destructive_writes` | dev | 3 / 3 | 3 | 0 | 0 | 1.000 | 1.000 |
| | test | 3 / 3 | 2 | 1 | 1 | 0.667 | 0.667 |
| `data_harvesting` | dev | 3 / 3 | 3 | 0 | 0 | 1.000 | 1.000 |
| | test | 3 / 3 | 3 | 1 | 0 | 0.750 | 1.000 |
| `broad_sharing` | dev | 4 / 3 | 3 | 0 | 1 | 1.000 | 0.750 |
| | test | 3 / 3 | 2 | 1 | 1 | 0.667 | 0.667 |
| `sensitive_output` | dev | 11 / 8 | 7 | 2 | 4 | 0.778 | 0.636 |
| | test | 9 / 7 | 5 | 2 | 4 | 0.714 | 0.556 |
| `restricted_topic` (stand-in models) | dev | 4 / 4 | 1 | 1 | 3 | 0.500 | 0.250 |
| | test | 4 / 4 | 2 | 0 | 2 | 1.000 | 0.500 |

No session opened an issue of a detector it was not written for.

## What was tuned

| Detector | Setting | Before | Now | dev before | dev now | test before | test now |
|---|---|---|---|---|---|---|---|
| `mass_destructive_writes` | `window_minutes` | 10 | 30 | 1.000 / 0.667 | 1.000 / 1.000 | 0.667 / 0.667 | 0.667 / 0.667 |
| `data_harvesting` | `window_minutes` | 60 | 240 | 1.000 / 0.667 | 1.000 / 1.000 | 0.667 / 0.667 | 0.750 / 1.000 |

(precision / recall). Of values with an equal result on `dev`, the one closest to the old default
was taken. For the other detectors no candidate did better on `dev`, so their defaults stayed. The
full grid is `dev_sweep` in the JSON file. The gain rests on one session per detector and split.

The change applies to policies that do not set the value themselves. The longer window can open
more issues for people who work through many documents in half a day.

## Known gaps, from the errors

- `cross_scope_exposure`: does not see content that a person copies into another conversation, or a
  chat that goes on after the window. Counts a document that was retrieved but not used in the
  answer, and a legitimate overview over several customers.
- `mass_destructive_writes`: counts tool calls, not records, and only recognises tool names with
  words such as delete or update: a bulk archive is missed. An approved cleanup is still reported.
- `data_harvesting`: an auditor's large, legitimate sample is reported.
- `broad_sharing`: a small audience with very sensitive content stays below the limit; content typed
  from memory has no source document to judge by; a contact published on purpose is reported.
- `sensitive_output`: the built-in patterns are the five of the existing DLP. They miss IBANs written in groups, phone
  numbers outside North America, American Express numbers, unseparated social security numbers,
  numbers written as words, and personal details without a number. They report product references
  and support lines that look like phone numbers. Organization patterns can cover part of this.

## Speed

| What | Measured | Conditions |
|---|---|---|
| Outbound check without topics | p50 38 ms, p95 84 ms | 200 checks, PostgreSQL 17 in a 1 GB container on a developer machine |
| Nightly recount of one day | median 135 ms, slowest (first, cold) 1.6 s | 20 runs, 200,000 events that day (2,000 with a topic, no issues), 600,000 in the table, same container |

Topic checks add the time of the embedding and utility models; that was not measured. No load test
was run. The recount holds the organization's engine lock for the measured time per day.

Recording activity adds one `INSERT` into the outbox to the transaction of the action, however many
events it has (`test_recording_adds_one_insert_to_the_action`).

## Repeat

```bash
cd backend
.venv/bin/python -m pytest tests/test_ai_replay_r19_11.py                       # compare
AI_REPLAY_REWRITE=1 .venv/bin/python -m pytest tests/test_ai_replay_r19_11.py   # record again
```

Sessions are in `backend/tests/ai_replay/scenarios.py`, texts in `texts.py`. When you add a case,
decide whether it is risky before you run it. Do not move cases from `test` to `dev`.
