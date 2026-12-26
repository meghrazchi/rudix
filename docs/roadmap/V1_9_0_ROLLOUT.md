# 1.9.0 defaults, rollout, and privacy record

Status: AI Protect is implemented and off. With its three flags off no activity is recorded, no
answer or delivery is checked, and uploads follow the `DLP_*` settings as before. Nothing in this
record was measured in staging, with a real model, or on customer data (see "Not yet verified").

## Switches

The flags follow the F159 order: an organization's own value wins over the environment. In the
environment they are named `FEATURE_ENABLE_<FLAG>`.

| Setting | Package | Default | Meaning |
|---|---|---|---|
| `ai_security_monitoring` | R19-02 to R19-04, R19-08 | off | Records activity, opens issues, counts insights. |
| `data_scan_policies_v2` | R19-05, R19-06 | off | Data scan policies at ingestion, findings, rescans. |
| `ai_security_inline_guard` | R19-07 | off | Checks before content leaves Rudix, and blocked topics in answers. Without it nothing is held back. |
| `AI_SECURITY_GUARD_CHAT_ANSWERS` | R19-07 | `false` | Also checks answers shown inside Rudix. They are then not streamed. |
| `AI_SECURITY_INLINE_TIMEOUT_MS` | R19-07 | `3000` | Time for one check. After it, `block` policies stop deliveries to the outside; the rest goes on and is audited as unchecked. |
| `AI_SECURITY_TOPIC_UNCHECKED_ACTION` | R19-05 | `withhold` | What happens to an answer whose topic could not be checked. `allow` lets it through. |
| `AI_SECURITY_TOPIC_HIGH_SIMILARITY`, `AI_SECURITY_TOPIC_MEDIUM_SIMILARITY` | R19-05 | `0.6`, `0.45` | Topic thresholds. They depend on the embedding model and are not tuned. |
| `AI_SECURITY_NOTIFY_MIN_SEVERITY` | R19-04 | `high` | From this severity on a new issue notifies people. A policy with the action `alert` always does. |
| `AI_SECURITY_EVENT_RETENTION_DAYS` | R19-02 | `90` | Activity events. An organization may set 7 to 730. |
| `AI_SECURITY_ISSUE_RETENTION_DAYS` | R19-02 | `365` | Issues, findings, and daily counts. An organization may set 30 to 3650. |

Limits, batch sizes, and model call budgets are in `.env.example` (`AI_SECURITY_*`).

## Rollout procedure

1. Deploy with the flags off and run the migrations `20261220_0001` to `20261220_0010`. They only
   add tables, columns, and indexes. With separate database roles, set `DATABASE_MAINTENANCE_URL`;
   retention and the monthly partitions need it. Beat must run.
2. Load the alerts in `infra/observability/prometheus/rules/ai_security.yml`.
3. In staging, turn on `ai_security_monitoring` for one organization. The built-in policies of
   organizations that existed before the upgrade are disabled: enable them with the action
   `record`. Set scope labels on collections; without them each collection is its own scope.
4. Stay with `record` for at least one release cycle. Review the issues, mark false positives, and
   adjust thresholds. `V1_9_0_DETECTION_BASELINE.md` lists known errors of each detector.
5. Turn on `data_scan_policies_v2`. Start policies with the action `warn`; saving one
   starts a rescan of the documents that exist. Review the findings before using a stronger action.
6. Measure restricted topics with the real embedding and utility models before a topic is blocked.
   The replay set uses stand-in models and says nothing about their quality.
7. Turn on `ai_security_inline_guard`, measure the delay of answers and deliveries, and only then
   set `require_approval` or `block` on a policy. Rotate the secret of webhooks created before
   1.9.0: they are unsigned until then.
8. In production repeat this per organization. Enforce only after the results of that
   organization were reviewed, and tell its users first (see "Privacy").

What to watch:

| Alert | Meaning |
|---|---|
| `RudixAiSecurityDetectionLagHigh` | Activity waits more than 15 minutes. |
| `RudixAiSecurityIssueErrors`, `RudixAiSecurityDetectorErrors` | Something was detected or skipped without an issue. |
| `RudixAiSecurityActivityLost` | Activity was not recorded. |
| `RudixAiSecurityOutboundUnchecked`, `RudixAiSecurityAnswersUnchecked` | Checks fail or run out of time. |
| `RudixAiSecurityTopicCallsUsedUp`, `RudixAiSecurityTopicChecksFailing`, `RudixAiSecurityTopicsBehind` | Topic model calls are used up, fail, or lag. |
| `RudixAiSecurityContentDetectorFailing`, `RudixAiSecurityRescanFailing` | Document scans are incomplete. |
| `RudixAiSecurityWindowCapped` | A detector looked at part of a busy window only. |
| `RudixAiSecurityRetentionFailing` | Old records are not deleted. |

## Rollback

- Turn the flag off. A process may use the old value for `AI_SECURITY_FLAG_MEMO_SECONDS` (30).
  Records stay until their retention ends.
- Documents that a policy restricted stay out of assistant and agent retrieval after the flag is
  off. To release them, disable the policy or accept the finding and let the rescan finish while
  the flag is still on. A failed, quarantined, or blocked document must be processed again.
- `alembic downgrade 20261215_0002` removes the schema. It deletes every label, policy, issue,
  note, detector, and finding, makes restricted documents available again, drops the encrypted
  webhook secrets, and lets chat links show later messages again. Export what must be kept.

## Privacy and works council

This section describes what the software does. Whether monitoring is allowed, and who must be
asked, is for the operator to decide with its own advisers.

- **What is recorded.** For each assistant or agent action: who, when, on which surface,
  which documents and tools by id, and counts. No question, answer, document text, or matched
  value is stored in an event, issue, finding, notification, webhook, log, or metric (D31).
- **Reading text (D26).** An issue shows text only by reading it from the chat or run, for people
  with `ai_security:view_content`. By default that is only the role `security_admin`, not owners or
  admins. Each view writes `ai_security.issue.content_viewed` to the audit log.
- **Names (D27).** Lists and charts show a pseudonym. Opening an issue shows the name and writes
  `ai_security.issue.viewed`. A pseudonym is not anonymity: a person who can open issues can
  resolve it.
- **Retention (D29).** Activity 90 days; issues, findings, and daily counts 365 days. Each
  organization can change both. Deletion runs daily.
- **Deleted accounts.** An issue outlives the account of its actor. It keeps the user id in
  `correlation_key` and shows no name.
- **Notice.** While monitoring is on, every member sees a notice in the app. It is on by default,
  and people with `ai_security:manage` can turn it off. It does not replace informing users
  beforehand.
- **Purpose.** Detectors look for risky handling of data. They do not measure performance, and the
  results are not reliable enough to judge a person: at the shipped defaults some issues are wrong
  and some risky sessions are missed.

Questions to settle before the first production organization: legal basis and information of
users, who holds `ai_security:view_content`, who reviews the audit log, and the retention periods.

## Not yet verified

- Any run in staging or production, with real users, or for a full release cycle.
- Topic quality, confirmation cost, and answer delay with real embedding and utility models.
- Load beyond the timings in `V1_9_0_DETECTION_BASELINE.md`, and concurrent load from many
  organizations.
- Rescans on a large corpus with a live Qdrant.
- Delivery of alerts through a live Alertmanager.
- The browser tests use a mocked API. No test ran the screens against a live backend.
- Translations were not reviewed by native speakers.
