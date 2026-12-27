# Automations Plan

- Owner: product and platform
- Status: **First release built** (AU-00 to AU-12), behind the flag `automations`, off by default. The pilot (AU-13) and everything else is planned.
- Last Updated: 2026-12-27
- Code facts read on: `develop` at `807f968f`
- Related docs: [ADR 0001](../adr/0001-chat-first-white-app-ui.md), [APP_UI_REDESIGN_PLAN.md](./APP_UI_REDESIGN_PLAN.md), [TOKEN_EFFICIENCY_PLAN.md](./TOKEN_EFFICIENCY_PLAN.md), [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md), [agentic architecture](../13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md)

Contents: [1 Summary](#1-summary) · [2 Who needs what](#2-who-needs-what) · [3 What exists today](#3-what-exists-today) · [4 Catalogue](#4-catalogue-of-ready-made-automations) · [5 User experience](#5-user-experience) · [6 How it works](#6-how-it-works) · [7 Safety](#7-safety-and-permissions) · [8 Cost](#8-cost-control) · [9 Quality](#9-quality-and-success) · [10 Delivery](#10-delivery-plan) · [11 Decisions](#11-owner-decisions) · [12 Sources](#12-sources)

The tables, API, and worker design are in the second file:
[AGENT_AUTOMATIONS_TECHNICAL_DESIGN.md](./AGENT_AUTOMATIONS_TECHNICAL_DESIGN.md) (T1 to T11).

## 1. Summary

**The idea.** People ask Rudix the same things again and again: what changed, what expires soon,
is there news about a customer. An automation asks for them, on time, and shows a short answer
with sources. If nothing changed, it says nothing.

**How it feels.** A person gets a good answer in chat and clicks **Repeat this**. A card says
"Every Monday at 08:00, using all my sources". They click **Turn on**. That is all. They can also
write "tell me when a document about Acme changes", or pick a ready-made automation from a small
gallery. Results wait in one place and open with their sources. Email is optional.

**What we build.** Sixteen ready-made automations over three releases. Each one is a fixed recipe
with a few settings, not a free-running agent. Recipes use the chat answer pipeline, the search
and the permission checks that exist today. No new service, container, or library is needed.

**Four promises to the user.**

1. *It sees only what you can see.* Every run and every reader is checked again, at that moment.
2. *Every statement has a source.* If there is no support, it says so.
3. *It is quiet.* Nothing new means no message.
4. *It never changes anything by itself.* The planned releases only read and report. Anything that
   sends or changes data comes later and always asks first.

**What it costs.** Most checks compare dates and versions and use no AI model. A model runs only
when there is something to say, within a budget per run, organization, and month.

**First release (recommended).** Five automations:

| Automation | Why first |
|---|---|
| Repeat a question | Useful for everybody; needs the least new code |
| What changed this week | The clearest reason to come back |
| Tell me about a topic | Covers new and changed documents about anything |
| Dates coming up | High value, no model call |
| Source problems (admins) | No model call; broken sources make every answer worse |

**Needed before that.** The app does not yet keep reliable facts about *when* a document changed
(section 3.3). A digest built on wrong facts would be worse than none, so this is fixed first.

**Name.** The sidebar entry "Agent tasks" becomes **Automations**. "Agent" describes our
technology; "automation" describes what the person gets. One-time agent tasks stay, as a tab.

**Needed from the owner.** Ten decisions in section 11, each with a recommended default. If all
defaults are accepted, work can start.

## 2. Who needs what

Rank is value against effort. **These ranks are judgement**, based on what the product stores
today and what comparable products offer. We have no usage data or interviews for them. The pilot
(package AU-13) must confirm or change the order.

| Rank | Person | Job in their words | Value | Effort | Automation |
|---|---|---|---|---|---|
| 1 | Member | "I ask this every Monday" | High | Low | A1 |
| 2 | Member, team lead | "What changed while I was busy?" | High | Medium | A2 |
| 3 | Member | "Tell me when something about X appears" | High | Medium | A3 |
| 4 | Team lead, knowledge owner | "Which contracts end soon?" | High | Low | A4 |
| 5 | Admin | "Is a source broken?" | High | Low | A5 |
| 6 | Knowledge owner | "Which documents are out of date?" | High | Low | A6 |
| 7 | Reviewer, member | "What is different in the new policy?" | High | High | A7 |
| 8 | Team lead | "What was decided in our meetings and tickets?" | High | Medium | A8 |
| 9 | Knowledge owner | "What do people ask that we cannot answer?" | Medium | Medium | A9 |
| 10 | Reviewer | "Is this approved answer still right?" | Medium | Low | A10 |
| 11 | Admin | "What did we use and spend?" | Medium | Low | A11 |
| 12 | Team lead | "Put the key facts of new files in a table" | High | High | A12 |
| 13 | Knowledge owner | "Do two documents say different things?" | Medium | High | A13 |
| 14 | Team lead | "What must a new colleague read?" | Medium | Medium | A14 |
| 15 | Admin | "Did quality drop?" | Medium | Low | A15 |
| 16 | Admin, reviewer | "Test again after big content changes" | Medium | Medium | A16 |

What has evidence:

- Repeating a question from a chat is offered by other assistants. ChatGPT creates tasks from a
  conversation [S1]; Microsoft Copilot has "Schedule this" on a prompt [S2]. This shows the
  pattern is known to users, not how much it is used.
- Fewer, predictable messages help. A study with 237 people found that phone notifications in
  three batches a day improved attention and lowered stress, while no notifications at all raised
  anxiety [S9]. It studied phones, not work digests, so it supports the direction only.
- The two repeating jobs that exist today (evaluation schedules, connector syncs) show the
  technical pattern works in this code base.

What people need from all of them, and how the plan answers it:

| Need | Answer |
|---|---|
| Nothing to learn | Start from a sentence or a click; defaults for everything |
| Trust | Preview with real data before turning on; sources on every statement |
| Calm | One inbox, quiet when nothing is new, pause with one click |
| Control | Plain list, last result, next run, **Run now**, **Pause**, **Delete** |
| Privacy | Private by default; sharing never shows more than the reader may see |

## 3. What exists today

All paths are relative to the repository root.

### 3.1 Parts we reuse

| Part | Where | Use |
|---|---|---|
| Cron and time zone rules | `backend/app/domains/evaluations/services/schedule_times.py` | Move to a shared module (T2) |
| Claiming due schedules, one run after downtime, owner checked per run | `backend/app/application/evaluations/schedule_runner.py`, `backend/app/domains/evaluations/repositories/schedules.py` | Same method |
| Edit makes the editor the owner; organization limit under a lock | `backend/app/application/evaluations/schedules.py` | Same limit method; ownership rule differs (7.2) |
| Fair picking of due syncs per organization | `backend/app/domains/connectors/services/sync/schedule.py` | Same idea |
| Saving a follow-up task in the same transaction | `backend/app/application/outbox.py` | Start of runs, wake events, email |
| Current permissions of a user in a worker | `backend/app/application/agents/worker_execution.py` (`rebuild_principal`) | Start of every run |
| Lease and recovery of dead runs | `backend/app/application/agents/run_reaper.py`, `backend/app/models/agent.py` | Same columns and method |
| Chat answer with citations, run without a chat session | `backend/app/application/chat/transports/evaluation.py`, `backend/app/application/chat/pipeline/stages/evaluation_persist.py` | Model for an `automation` transport |
| Source choice | `SourceScopeRequest` in `backend/app/domains/chat/schemas/chat.py` | "Where to look" |
| Fingerprint of readable documents | `backend/app/application/chat/permission_fingerprint.py` | Skip unchanged runs |
| Document permission filter | `backend/app/domains/agents/services/document_access.py`, `backend/app/application/chat/citation_access.py` | Run and read checks |
| Who can open an item in its source | `backend/app/models/connector_access.py` | Included in the filter |
| Finding disagreement by rules, without a model | `backend/app/domains/chat/services/source_disagreement.py` | A13 |
| Dates, review status, "replaced by" | `backend/app/models/document.py` | A4, A6 |
| Organization-defined fields | `backend/app/models/metadata.py` | A4, A12 |
| Approved answers with owner and review date | `backend/app/models/verified_answer.py` | A10 |
| Questions without a good answer | `KnowledgeGap` in `backend/app/models/query_analytics.py` | A9 |
| In-app notices and email with user preference | `backend/app/models/notification.py`, `backend/app/domains/email/services/email_service.py` | Delivery |
| Check before content leaves Rudix | `backend/app/application/ai_security/outbound_points.py` | Later delivery with content |
| Feature flags per environment and organization | `backend/app/domains/admin/services/feature_flag_service.py` | `automations` flag |
| Small model for simple tasks | `backend/app/domains/chat/services/aux_llm.py` | Reading the user's sentence, sorting |

### 3.2 Similar things we do not extend

- **Agent runs** (`backend/app/models/agent.py`, `/agent/runs`). One-time work with steps and
  approvals. The default mode (`plan`, `backend/app/domains/agents/services/runtime_plan.py`),
  when no documents are selected, works on at most the ten most recently updated ones. That suits
  "summarize these files", not "answer from everything I can read". Automations use the chat
  pipeline instead. Recorded offline measurements in
  [TOKEN_EFFICIENCY_PLAN.md](./TOKEN_EFFICIENCY_PLAN.md) also show that a standard chat question
  uses 6,514 input tokens and an agent run with six tool calls 30,304.
- **Agent presets** (`backend/app/domains/agents/services/workflow_planner_service.py`). Six
  presets with a plan preview. Their actions such as export and share are labels only. Two of the
  ideas (policy comparison, onboarding) become A7 and A14.
- **Organization workflows** (`OrgWorkflow` in `backend/app/models/org_memory.py`). Saved
  question steps behind a flag that is off. No schedule, no results. It stays as it is; after the
  first release the owner decides whether it is removed.
- **Reports** (`backend/app/interfaces/http/reports.py`, `backend/app/models/report.py`). Pages
  for admins, opened by hand. A11 and A15 read the same services; they do not copy them.
- **Evaluation schedules** keep their table and pages. They run test sets, not user work.

### 3.3 Gaps that block a truthful digest

| Gap | Effect | Fixed in |
|---|---|---|
| The indexed time of a document version is not written during normal ingestion (`mark_version_indexed` has no production caller) | "New since Monday" cannot be answered | AU-01 |
| A content update from a connector creates no document version (`ingestion_bridge.py`) | "Changed since Monday" is wrong for synced files | AU-01 |
| `updated_at` of a document also moves for changes a reader does not care about | Would report changes that are none | AU-01 |
| Versions keep checksums but no text, and old chunks go away on reindex | "What changed inside" cannot be shown | AU-15 |

## 4. Catalogue of ready-made automations

Cost classes count model calls per run that has something to say. A run with nothing new uses no
model in every class except where noted.

| Class | Meaning |
|---|---|
| None | No model call |
| Low | One answer call, or a few calls to the small model |
| Medium | Up to about five calls |
| High | One call per document; always has a document cap |

Shared rules, not repeated below:

- **Defaults.** Weekly means Monday 08:00 in the time zone of the owner's profile. "Where" is
  "All my sources". Results are private. Email is off.
- **Who.** "Everyone" means every person who may use chat.
- **Failure.** A run that cannot finish keeps the earlier result, says so in plain words, and is
  tried again. It never shows a half result as complete. After three failed runs in a row the
  automation pauses and tells the owner.
- **Status.** *Reuse*: the steps exist. *Build*: new code. R1 to R3 is the release.

### A1. Repeat a question (R1)

- **User says:** "Do this every Monday."
- **Trigger:** schedule, weekly.
- **Inputs:** question (from the chat turn), when, where.
- **Steps:** fingerprint of the sources (reuse) → chat pipeline (reuse) → citation check (reuse) → save (build).
- **Output:** answer with sources; a line "Same as last week" when sources did not change.
- **Who:** everyone. **Cost:** Low.
- **Fails safely:** no support in the sources gives "I could not find this in your sources", never a guess.

### A2. What changed this week (R1)

- **User says:** "Show me what changed in my sources."
- **Trigger:** schedule, weekly.
- **Inputs:** when, where.
- **Steps:** list of new, changed, and removed documents since the last run (build, no model) → permission filter (reuse) → group by source (build) → one short summary of the most important changes from their text (reuse small or answer model).
- **Output:** up to three sentences on top, then the list with links. At most 20 items, then "and 34 more".
- **Who:** everyone. **Cost:** Low.
- **Fails safely:** if the summary fails, the plain list is shown. Removed documents show only as a count, so no title of a lost document is revealed.

### A3. Tell me about a topic (R1)

- **User says:** "Tell me when a document about Acme appears or changes."
- **Trigger:** event (document indexed), collected into at most one message a day.
- **Inputs:** topic, how fast (once a day), where.
- **Steps:** changed documents since the last run (build) → search for the topic inside only those documents (reuse) → small model confirms "about the topic or not" for close cases (build) → one sentence per match with its source.
- **Output:** list of matches with one sentence each and the passage.
- **Who:** everyone. **Cost:** Low; no model when no changed document matches.
- **Fails safely:** uncertain matches are shown under "Maybe related", not dropped.

### A4. Dates coming up (R1)

- **User says:** "Remind me before contracts expire."
- **Trigger:** schedule, weekly.
- **Inputs:** which dates (expiry and review), how early (30 days), where.
- **Steps:** read `expiry_date`, `review_date`, `review_due_date`, and organization date fields (reuse data, build query).
- **Output:** table: document, date, days left, owner. New entries are marked.
- **Who:** everyone, for documents they can read. **Cost:** None.
- **Fails safely:** says how many documents in the chosen place have no date, so an empty list is not read as "nothing expires". Finding dates inside the text is A12, not a guess here.

### A5. Source problems (R1)

- **User says:** "Tell me when a source stops working."
- **Trigger:** event (sync finished or failed), at most one message a day per source.
- **Inputs:** which sources (all).
- **Steps:** read connection status and sync runs (reuse) → same problem is told once until it is solved (build).
- **Output:** source, problem in plain words, since when, button **Fix connection**.
- **Who:** admins and owners. **Cost:** None.
- **Fails safely:** a daily check runs also when no event arrives. Error text is a safe code, never a provider message.

### A6. Documents to review (R2)

- **User says:** "Which documents are out of date?"
- **Trigger:** schedule, monthly, first Monday.
- **Inputs:** where, not changed for (12 months or the document's own limit).
- **Steps:** freshness rules (reuse `source_freshness_service.py`) → most used first, from citation counts (build query).
- **Output:** list with the reason, links to **Mark as current** and **Replace** on the document.
- **Who:** knowledge owners, reviewers, admins. **Cost:** None.
- **Fails safely:** changes nothing; the person decides per document.

### A7. What is different (R2)

- **User says:** "Compare the new travel policy with the old one."
- **Trigger:** manual for two documents; event when a watched document gets a new version.
- **Inputs:** document or pair.
- **Steps:** line up sections (build) → find changed sections without a model (build) → one call explains the changed sections only (reuse answer model).
- **Output:** "Changed", "Added", "Removed", each with both passages and pages.
- **Who:** everyone who may read both. **Cost:** Medium.
- **Fails safely:** without earlier text it says "I have no earlier text of this document" and offers to compare from the next change on. Needs AU-15.

### A8. Meeting and ticket summary (R2)

- **User says:** "Every Friday, sum up our project tickets and meeting notes."
- **Trigger:** schedule, weekly.
- **Inputs:** where (required: pick a source or collection), when.
- **Steps:** changed items since the last run (build) → group by project or thread (build) → one call per group, then one to join them (reuse).
- **Output:** Decisions, Open points, Blocked; each line with its source.
- **Who:** everyone. **Cost:** Medium, at most five groups; the rest is listed without summary.
- **Fails safely:** a person is named with a task only when the source says so. No scoring of people's work (section 7.7).

### A9. Questions without an answer (R2)

- **User says:** "What do people ask that we cannot answer?"
- **Trigger:** schedule, weekly.
- **Inputs:** when.
- **Steps:** collect weak and missing answers (reuse) → group similar questions by meaning (build; today's grouping is by type) → suggest an owner from the closest collection (build).
- **Output:** themes with a count, no names of askers, button **Add a document** or **Write an answer**.
- **Who:** admins, reviewers. **Cost:** Low.
- **Fails safely:** a theme needs at least three different people, otherwise only a total is shown.

### A10. Approved answers to check (R2)

- **User says:** "Tell me when an approved answer may be wrong."
- **Trigger:** event (a cited document changed or was removed) and weekly for review dates.
- **Inputs:** none.
- **Steps:** join approved answers with changed documents (build query).
- **Output:** answer, what changed, button **Review**.
- **Who:** the answer's owner, reviewers. **Cost:** None.
- **Fails safely:** the answer is not changed or withdrawn automatically.

### A11. Usage and cost (R2)

- **User says:** "Send me our monthly usage."
- **Trigger:** schedule, first day of the month.
- **Inputs:** none.
- **Steps:** existing usage services (reuse).
- **Output:** five figures against last month and one line for each unusual change.
- **Who:** admins, owners. **Cost:** None.
- **Fails safely:** missing days show as "no data", not zero.

### A12. Facts from new files (R3)

- **User says:** "Put supplier, amount, and end date of every new contract in a table."
- **Trigger:** event (document indexed) in a chosen collection.
- **Inputs:** columns (suggested from the sentence, at most eight), where (required).
- **Steps:** find passages per column (reuse) → one structured call per document (build) → check that each value is in the quoted passage (build).
- **Output:** table with a source per cell; empty when not found; CSV download.
- **Who:** everyone. **Cost:** High, 25 documents per run, the rest next run.
- **Fails safely:** a value without a matching passage stays empty and is marked "Check". Writing into document fields is a later side effect and needs approval.

### A13. Documents that disagree (R3)

- **User says:** "Find documents that say different things."
- **Trigger:** schedule, monthly.
- **Inputs:** where (required: one collection).
- **Steps:** pairs from related documents (reuse) → disagreement rules (reuse) → small model checks the remaining pairs (build).
- **Output:** pairs with both passages, side by side.
- **Who:** knowledge owners, reviewers. **Cost:** Medium, 30 pairs per run.
- **Fails safely:** worded as "may disagree"; "Not a problem" hides the pair until one of them changes.

### A14. Reading list for a new colleague (R3)

- **User says:** "Make a starter pack for the support team."
- **Trigger:** manual; updated monthly if wanted.
- **Inputs:** team or topic, where.
- **Steps:** most cited and current documents (build query) → short description each and an order (reuse).
- **Output:** list of at most ten documents, each with "why read this", plus five common questions with answers.
- **Who:** everyone; sharing as in 7.3. **Cost:** Medium.
- **Fails safely:** the new colleague sees only the parts they may read.

### A15. Answer quality drop (R3)

- **User says:** "Tell me when answers get worse."
- **Trigger:** schedule, daily check.
- **Inputs:** none.
- **Steps:** existing answer quality figures (reuse `backend/app/interfaces/http/reports.py` services) → compare with the four weeks before (build).
- **Output:** message only on a clear drop, with a link to the report.
- **Who:** admins, reviewers. **Cost:** None.
- **Fails safely:** with too few answers in the period it stays silent and says so on its page.

### A16. Test after changes (R3)

- **User says:** "Run our test questions after big content changes."
- **Trigger:** event: many documents of a collection changed, at most once a day.
- **Inputs:** test set, cost limit.
- **Steps:** starts the existing evaluation run with its estimate and limit (reuse `backend/app/application/evaluations/run_creation.py`).
- **Output:** passed or failed against the reference run, with a link.
- **Who:** admins, owners. **Cost:** High, uses the evaluation limits.
- **Fails safely:** stops at the evaluation cost limit; never starts when one is active.

## 5. User experience

### 5.1 Rules

1. **Chat first.** The main way in is below an answer. Nobody needs to visit a builder.
2. **One sentence, one confirmation.**
3. **A real preview before it is turned on.** No sample data. A person can judge a result
   far more easily than a list of settings.
4. **At most three visible settings: What, When, Where.** The rest is under **Advanced**: email,
   answer language, how to handle "nothing new", share with, end date, limit per run.
5. **No cron, model, token, or step words** outside the admin page.
6. **One inbox.** The bell links to it. There is no second list of results.
7. **Same parts as other pages** (ADR 0001): list with detail drawer, white, one main button.
8. All states exist in six languages, right-to-left, by keyboard, and at 360 px width.

The [Microsoft guidelines for human-AI interaction](https://www.microsoft.com/en-us/research/blog/guidelines-for-human-ai-interaction-design)
[S10] support this: show what the system can do, make correction easy, explain why it did
something, encourage detailed feedback, and give global controls.

### 5.2 Names

| Thing | Name | Why |
|---|---|---|
| Sidebar entry | **Automations** (was "Agent tasks") | Says what it does. The search already knows the word (`frontend/src/lib/navigation/definition.ts`) |
| Address | `/automations`; `/workspace/agent` redirects to `/automations/tasks` | Old links keep working |
| Tabs | **Results**, **My automations**, **One-time tasks** | Results first: it is why people come |
| Action in chat | **Repeat this** | Shorter than "Schedule", also fits "when something changes" |
| One execution | "result" for users, "run" for admins | People care about the result |
| Not used in the interface | agent, workflow, trigger, recipe, job, cron | Our words, not theirs |

If the flag is off, the entry stays "Agent tasks" as today.

### 5.3 Start in chat

Under an answer, next to the existing actions (`frontend/src/components/chat/ChatTurnActions.tsx`):

```text
  Three support contracts end in the next quarter. [1][2]

  [Copy] [Save] [Share] [Repeat this]
```

**Repeat this** opens the card. No model call is needed when the question stands on its own. For a
follow-up question ("and in Berlin?") the card shows the complete question that chat already
worked out, or asks the person to complete it.

```text
+--------------------------------------------------------------+
| Repeat this                                                  |
|                                                              |
| What    Which support contracts end in the next 3 months?  / |
| When    Every Monday at 08:00                              v |
| Where   All my sources                                     v |
|                                                              |
| Based on the answer above.                       Advanced  > |
|                                    [Cancel]     [Turn on]    |
+--------------------------------------------------------------+
```

The answer above is the preview, if scope and question are unchanged. If either changes, the main
button is **Show preview** first.

Writing it as a sentence works too: "Tell me when a document about Acme changes". A simple word
check finds likely requests; only then the small model fills the same card. The card always
appears, and nothing is saved without **Turn on**. A wrong guess costs one click: **Just answer**.

After **Turn on**, chat shows: "Done. Next result: Monday, 4 January, 08:00. [See automations]"

### 5.4 Automations page, first visit

```text
Automations
Let Rudix check your sources and tell you what matters.

[ What should Rudix do for you?                              -> ]

Popular
+---------------------------+  +---------------------------+
| What changed this week    |  | Tell me about a topic     |
| New and changed documents |  | When something appears    |
| in your sources           |  | or changes                |
+---------------------------+  +---------------------------+
+---------------------------+  +---------------------------+
| Dates coming up           |  | Repeat a question         |
| Before contracts and      |  | The same question, with a |
| policies expire           |  | fresh answer              |
+---------------------------+  +---------------------------+
```

The gallery shows only what the person may use and what can work: "Source problems" appears for
admins only, and no card appears whose source type is not connected. At most six cards, then
**Show all**.

### 5.5 Preview

```text
< Back
What changed this week

What    New and changed documents
When    Every Monday at 08:00                                 v
Where   All my sources                                        v
Advanced >

Preview, from the last 7 days
----------------------------------------------------------------
The travel policy now needs approval above 500 EUR. [1] Two new
supplier contracts were added. [2][3]

Changed   Travel policy              SharePoint    Tuesday
New       Contract Nordwind          Google Drive  Wednesday
New       Contract Sonnenfeld        Google Drive  Wednesday
----------------------------------------------------------------
                                       [Cancel]     [Turn on]
```

- Loading: "Looking through your sources..." with **Skip preview**. Leaving the page is safe.
- Nothing found: "Nothing changed in the last 7 days. You can still turn this on."
- Failed: "The preview did not work. Try again, or turn it on and see the first result on Monday."

### 5.6 Results (the inbox)

```text
Automations     [Results 2]  [My automations]  [One-time tasks]

Today
 o  What changed this week       3 changes: 1 changed, 2 new  08:00
 o  Tell me about "Acme"         1 new document               07:10
Earlier
    Dates coming up              2 contracts in 30 days       21 Dec
    Repeat: Open support cases   Nothing new                  21 Dec
```

Opened, in the drawer:

```text
What changed this week                       Monday, 28 Dec  [x]
----------------------------------------------------------------
The travel policy now needs approval above 500 EUR. [1] ...

Sources  [1] Travel policy, page 3   [2] Contract Nordwind ...

Was this useful?  [Yes] [No]
[Ask a follow-up]                    [Edit]  [Pause]
You get this because you turned on "What changed this week".
```

**Ask a follow-up** opens a new chat with the question, the result, and the same sources, using
the reader's own permissions. Chat home shows at most one quiet line, "2 new results", when there
are any. Results do not fill the list of chats.

### 5.7 My automations

```text
[ What should Rudix do for you?                    -> ]   [Gallery]

 Name                      When                Last result
 What changed this week    Mondays 08:00       Today, 3 changes   On
 Tell me about "Acme"      Once a day          Yesterday, 1 new   On
 Dates coming up           Mondays 08:00       Needs attention    Paused
```

A click opens the drawer: the same three settings, **Run now**, **Pause** or **Turn on**, last ten
results, **Delete**. Deleting asks: "Delete this automation and its results?"

### 5.8 Admin page

`/admin/ai/automations`, one page, three parts:

```text
Automations for this organization                       [On  v]
This month   412 results   Cost 6.80 USD of 20.00 USD
----------------------------------------------------------------
Needs attention
  Owner left     Weekly contracts (Sales)          [Take over]
  Failing        Ticket summary (Support)          [Pause]
All automations          person, type, status, cost this month
Settings       Monthly budget [20 USD]   Email allowed [On]
```

The figures are examples. Admins see name, type, owner, status, and cost, **not** the content of
private results. The name can contain a topic a person typed; decision D9 covers this.

### 5.9 Copy for every state

| State | Text | Button |
|---|---|---|
| Results, empty | "No results yet. Your first one arrives Monday at 08:00." | Run now |
| Results, no automations | "Let Rudix check your sources and tell you what matters." | gallery |
| My automations, empty | "You have no automations. Start with one of these." | gallery |
| Nothing new | "Nothing new since 21 December. I checked 214 documents." | - |
| Loading | gray lines, no text | - |
| List did not load | "We could not load your automations." | Try again |
| Run failed | "This did not work today. We will try again at 09:00. Your last result is still here." | Run now |
| Paused after failures | "Paused because it failed three times." + one plain reason | Turn on |
| Not enough support | "I could not find this in your sources." | Change where to look |
| Partly hidden (shared) | "Part of this result is hidden because you cannot open its sources." | - |
| Fully hidden (shared) | "You cannot open the sources of this result." | - |
| Access lost | "Paused because you can no longer open the chosen sources." | Change where to look |
| Source removed | "Paused because Google Drive was disconnected." | Change where to look |
| Forbidden page | "You do not have access to this automation." | Go to my automations |
| Turned off by admin | "Automations are turned off for your organization. Your settings are kept." | - |
| Personal limit | "You have 10 active automations. Pause one to add another." | See automations |
| Organization limit | "Your organization reached its limit of automations. Ask an admin." | - |
| Budget reached | "The monthly budget is used up. Automations continue on 1 January." | admin: Change budget |
| Too many requests | "Too many tries. Please wait a minute." | - |
| Late run | "This result is late: Rudix was not available at 08:00." | - |

Error texts show a request ID in small print, as other pages do.

### 5.10 Messages

- In the app: one notice per result with news. No notice for "nothing new" unless switched on.
- Several results within one hour become one notice: "3 new results". Low default frequency and
  summaries are also common design advice [S11].
- Email is off by default. It holds the name, a count, and a link. **No document text**, so an
  email never shows more than the reader may see later.
- Every message has a link to pause. A person who opened none of the last eight results is asked
  once, in the app: "Is this still useful?" It is not paused silently. ChatGPT may pause inactive
  tasks by itself [S1]; asking is kinder, because dates and problems are rare but important.

## 6. How it works

The details are in the [technical design](./AGENT_AUTOMATIONS_TECHNICAL_DESIGN.md). In short:

```text
 clock (beat, every minute) ----+
 document indexed / sync done --+--> next_run_at --> claim --> run (worker)
 Run now -----------------------+                                 |
                                                                  v
   owner still allowed? -> anything new? -> budget left? -> recipe -> check
        | no                 | no             | no                       |
        v                    v                v                          v
      pause            "nothing new"        pause               result -> notice
                       (no model call)                                -> email link
```

**Fixed recipes, not free agents.** Each automation is a small piece of tested code with typed
settings. Anthropic's guidance separates workflows with "predefined code paths" from agents that
choose their own steps, and advises the simplest solution that works [S7]. A recipe has a known
cost, can be tested with recorded answers, and gives document text no way to choose the next step.
A sentence that fits no recipe becomes A1, a repeated question.

**One rule for time.** Every trigger only sets `next_run_at`. An event does not start a run; it
moves the next check forward. A sync that brings 5,000 files wakes an automation once.

**One run at a time, once per tick.** Kubernetes documents the same care for its scheduled jobs:
starts are approximate, so work "should be idempotent", overlap can be forbidden, and after many
missed starts only the latest one runs [S3]. After downtime a person gets one late result, not ten.

**Truthful changes.** A run compares the documents the owner can read now with a list of what the
last successful run saw. It does not trust a single time stamp.

## 7. Safety and permissions

The OWASP guidance for language model applications advises the fewest functions and permissions,
acting in the user's own context, approval for actions with high impact, and checks in the called
system itself [S5]. The OWASP list for agentic applications names goal hijack, tool misuse, and
identity and privilege abuse among its main risks [S6]. The rules below apply that advice.

### 7.1 A run acts as its owner

- Permissions are read from the database at the start of every run and once more before the result
  is saved and before a message goes out. No token or saved role is used.
- The chosen sources limit the run further. They never add access.
- Service accounts and API keys cannot own automations. Bots and MCP do not offer them.
- Admin automations check the admin role at every run, not only when they are turned on.

### 7.2 Owner leaves or loses access

| Event | What happens |
|---|---|
| Owner is removed or inactive | Automations pause in the same step as the removal. A run that is active stops at its next check and saves nothing |
| Owner loses a role an automation needs | Paused with the reason |
| Owner loses some documents | The run continues with what is left |
| Owner loses all chosen sources | Paused with the reason |
| Admin takes over | The admin becomes the owner. It runs with **the admin's** permissions, starts with an empty memory, needs a new preview, and does not show earlier private results |
| Nobody takes over | Deleted after 90 days, together with its results |

Only the owner may edit. This differs from evaluation schedules, where an edit by another person
makes that person the owner. A private automation should not change hands by accident.

### 7.3 Who may read a result

- First release: only the owner.
- Second release: named people of the same organization. No groups, no public links.
- Each result part stores **every document the model was given for it**, not only the cited ones.
  A reader sees a part only if they may read all of them now. Otherwise the part is replaced by
  one neutral sentence, without titles or counts.
- This check runs on every read, also for the owner. Losing access hides old results at once.
- If a document is deleted, parts that used it are removed. If it is restricted from AI
  (`restricted_from_ai`), they are hidden.
- **Ask a follow-up** always runs as the reader.

### 7.4 Text in documents is data

- Document text never reaches the step that reads the user's sentence. Automations are created
  only from what the person typed, never from an answer or a document.
- Recipe, time, recipients, sources, and budget are fixed before the first document is read, and
  no model output can change them.
- Model output must match a fixed shape. Extra fields are dropped. Citations must point to
  passages given in this run.
- The existing checks for injected instructions run in the chat pipeline and for text used outside
  of it.
- Results are shown with the existing safe answer renderer. No remote images, no active content,
  links only to documents in Rudix. CSV cells are protected against being read as formulas.

### 7.5 Side effects

Releases R1 to R3 only read, with one exception: A16 starts an existing evaluation run, which an
admin confirms with its cost limit when turning it on. If later automations send or change
something (create a ticket, fill a document field, post in a channel), these rules apply from the
start:

- declared as `side_effect` in the tool registry, not offered through MCP;
- approval by the owner for each run, showing exactly what will be sent; any change needs a new
  approval; no answer in time means no action;
- an idempotency key from automation, run, and target;
- no action from text that the run found, only from settings the owner confirmed.

### 7.6 Content leaving Rudix

- Email carries no document text, so nothing new leaves.
- Any later delivery with content (email body, bot channel, webhook) needs its own exit point in
  `backend/app/application/ai_security/outbound_points.py` before it ships, and must not send when
  the check cannot run.
- AI Protect records automation activity under a new surface `automation`. Without it, repeated
  runs would look like a person reading at night.

### 7.7 Privacy

- Names of people asking are never shown in A9. Automations do not rate people or their work.
- Logs hold IDs, counts, durations, codes, and cost. No question, topic, title, or result text.
- Metrics have no organization or user in their labels.
- Audit entries: created, edited, turned on, paused (with reason), taken over, shared, deleted,
  organization settings changed. Not each run; the run table holds that.

### 7.8 Switches

| Switch | Who | Effect |
|---|---|---|
| `FEATURE_ENABLE_AUTOMATIONS` and organization override | operator, admin | Feature hidden; nothing starts; data stays |
| `AUTOMATIONS_PAUSED` (environment) | operator | No new run starts anywhere; pages still work; a banner says so |
| Automations on/off in the admin page | admin | The same for one organization |
| Recipe list `AUTOMATIONS_DISABLED_RECIPES` | operator | One recipe stops if it misbehaves |
| Pause | owner, admin | One automation |

Runs check the switches at the start and between steps. After turning on again, every automation
runs at its next normal time, without catching up.

## 8. Cost control

1. **Look before thinking.** A fingerprint of question, settings, recipe version, and readable
   documents is compared with the last successful run. Same fingerprint: "Nothing new", no model
   call. If a place has too many documents for a fingerprint, the change list (T4) decides.
2. **Read only what changed.** A2, A3, A8, and A12 use passages of changed documents only.
3. **Small model for small work.** Reading the user's sentence and sorting matches use the utility
   model. Sentences a person reads use the normal answer model.
4. **Reuse.** The fixed part of each prompt comes first so that provider caching can apply. Per
   document sentences may be reused for another automation only if the text version and the recipe
   are the same **and** the reader's permission is checked first.
5. **Hard limits**, checked before each model call with the estimated cost of that call:

| Limit | Proposed start value | When reached |
|---|---|---|
| Model calls per run | by recipe, section 4 | Stops, shows the complete parts and "I looked at 25 of 60 documents" |
| Cost per run | 0.25 USD | Same |
| Active automations per person | 10 | Cannot turn on another |
| Active automations per organization | 200 | Cannot turn on another |
| **Run now** and previews per person | 10 per hour | "Please wait" |
| Organization budget per month | 20 USD | Admin is told at 80 percent; at 100 percent runs that need a model stop until next month |

**These values are proposals, not measurements.** Ten active tasks matches a current limit in
Microsoft Copilot [S8]. The pilot replaces the money values with measured ones. Automations
without a model call continue when the budget is used up.

- Budget is reserved before a run and corrected afterwards, so parallel runs cannot pass it.
- Automation runs do not use up the person's daily questions. They have their own quota type,
  `automation_runs`. Otherwise a digest could block somebody from asking a question.
- Cost appears in the existing usage pages with the area `automation`.
- Members never see tokens or prices. Under **Advanced** they see "Uses little" or "Uses more".

Known reference: a standard chat question measured offline uses 2.0 calls and 6,514 input tokens,
in the balanced and economy profiles 1.0 call and 3,461
([TOKEN_EFFICIENCY_PLAN.md](./TOKEN_EFFICIENCY_PLAN.md)). A1 should be close to that. The other
recipes are not measured yet; AU-13 does this with recorded answers.

## 9. Quality and success

### 9.1 Before release, offline

No test calls a real model. Tests use fakes and recorded answers.

| Check | Must hold |
|---|---|
| Change list | Exact on a prepared set: new, changed, only renamed, removed, access lost, access gained, connector update |
| Nothing new | No model call and no notice in every unchanged case |
| Citations | Every sentence has a passage that was given in this run; invented passages are refused |
| Topic matches | Precision and recall recorded for a labelled set; the first measurement becomes the baseline that later changes must not fall below |
| Reading the sentence | Labelled sentences in six languages: right recipe, time, and place, and no card for normal questions |
| Injection | Documents with instructions cannot change recipe, recipient, place, or time |
| Isolation | Two organizations and two people with different access, for run, read, share, email, and admin list |
| Time | Both clock changes, end of month, leap day, changed time zone |

### 9.2 In use

- **Yes / No** below every result. "No" asks one question: Wrong, Not important, Too often,
  Missing something. "Too often" offers **Once a month**; "Wrong" goes to the existing feedback
  review (`backend/app/models/feedback_review_item.py`).
- A result that says "Nothing new" lists what was checked, so silence can be trusted.

### 9.3 Measures of success

Targets are set after the first four weeks of the pilot. Until then we only record.

| Question | Measure |
|---|---|
| Is it easy? | Share of started cards that are turned on; time from click to on |
| Is it useful? | Share of results with news that are opened; share of Yes; automations still on after 30 days |
| Is it calm? | Notices per person and week; share of pauses with "Too often" |
| Is it right? | Share of "Wrong"; refused citations |
| Is it reliable? | Share of runs that finish; minutes between planned and real start |
| Is it cheap? | Share of runs without a model call; cost per opened result |

A warning sign is many automations and few opened results. Then we send less, not more.

## 10. Delivery plan

Everything is behind the flag `automations`, off by default. Packages are small enough for one
review each. Every package updates its docs, passes the repository checks, and keeps full test
coverage of changed code.

### 10.1 First release (R1)

| Package | Content | Needs | Done when |
|---|---|---|---|
| AU-00 | Shared time rules: move `schedule_times.py`, old import stays, option for the skipped hour | - | Evaluation schedules behave as before; new clock change tests pass |
| AU-01 | Truthful changes: write indexed time, version for connector updates, index for the change list | - | Prepared change set gives the exact list; retry creates no second version |
| AU-02 | Tables, row security, portability entries, retention, settings, flag, quota type | - | Migration up and down on PostgreSQL; coverage tests for row security and portability pass |
| AU-03 | Engine: claim, run, lease, recovery, fairness, wake events, pause reasons | AU-00, AU-02 | One result per tick with two workers, a killed worker, and a repeated message |
| AU-04 | Chat transport `automation` | AU-02 | Same answer as chat for the same question and person; no session, no question quota |
| AU-05 | Results: parts, read check, deletion with documents, notice, API | AU-02 | Lost access hides a stored result on the next read |
| AU-06 | A1, A4, A5 | AU-03 to AU-05 | Section 4 rules; A4 and A5 make no model call |
| AU-07 | A2, A3 | AU-01, AU-06 | Offline sets of 9.1 pass |
| AU-08 | Budget, fingerprint, limits, usage area | AU-03, AU-04 | Parallel runs cannot pass the budget |
| AU-09 | Reading the user's sentence, card data, preview | AU-06 | Nothing is saved without confirmation; no added model call for normal questions |
| AU-10 | Pages: Automations, inbox, drawer, **Repeat this**, navigation, redirect | AU-05, AU-09 | All states of 5.9, six languages, keyboard, 360 px, browser test of the main path |
| AU-11 | Email with name, count, link; preference; grouped notices | AU-05 | No document text in any email, tested |
| AU-12 | Admin page, take over, pause on member removal, audit, AI Protect surface | AU-03, AU-08 | Removal pauses in the same transaction |
| AU-13 | Offline evaluation, token measurement, metrics, pilot, operator notes | all | Baselines recorded; one organization runs it for four weeks |

Order: AU-00, AU-01, AU-02 can start together. Then AU-03 and AU-04 with AU-05. Then recipes and
cost. Pages can start with recorded API answers as soon as T7 is agreed.

**If time is short**, ship A1, A4, and A5 with AU-00, AU-02 to AU-06, AU-08, the card part of AU-09,
AU-10, and the pause part of AU-12. This needs neither AU-01 nor the change list and is already useful.

Built: all except AU-13. Differences to the design are in T11 of the technical design. Not part of
the pages: agent tasks keep their own entry and address (no redirect from `/workspace/agent`), the
chat composer does not look for sentences that ask for an automation, and the start of the chat has
no line about new results.

### 10.2 Second release (R2)

| Package | Content | Needs |
|---|---|---|
| AU-14 | Sharing with named people, part-by-part check | AU-05, D5 |
| AU-15 | Keep section fingerprints and text of the previous version, with the same deletion rules as the document | AU-01, D7 |
| AU-16 | A7 | AU-15 |
| AU-17 | A8, A9 (grouping by meaning) | AU-07 |
| AU-18 | A6, A10, A11 | AU-06 |

### 10.3 Third release (R3)

| Package | Content | Needs |
|---|---|---|
| AU-19 | A12 with CSV | AU-08 |
| AU-20 | A13, A14 | AU-07, AU-14 |
| AU-21 | A15, A16 | AU-06 |
| AU-22 | Design for approved actions and channel delivery | D6; separate plan |

### 10.4 Tests

- Backend: success, validation, forbidden, other organization, safe error text for each route;
  worker tests with a repeated message, lost lease, and two workers; PostgreSQL tests for claims,
  row security, and indexes, because SQLite does not show these errors.
- Frontend: component tests for every state; browser test: answer → **Repeat this** → **Turn on**
  → **Run now** → open result → follow-up → **Pause**.
- Recorded answers only. No real tokens in tests or CI.

### 10.5 Migration and rollback

- Migrations only add tables, columns, and allowed values. They follow `20261227_0004`; the number
  is chosen when the package is merged.
- Index on `document_versions` is built without blocking writes.
- Versions created before AU-01 have no indexed time. No date is invented for them: the first run
  records the present state and reports from then on.
- Rollback step one is the flag, or `AUTOMATIONS_PAUSED`. Data stays. Older code ignores the new
  tables. The down migration deletes automations and results and is for development only.
- Allowed values added to existing checks (notice type, email type, AI Protect surface) cannot be
  removed while rows use them; the down migration says so and stops.
- The redirect from `/workspace/agent` stays for at least one release after the change.

### 10.6 Documents to update when built

`docs/07_API_DESIGN.md`, `docs/03_RAG_WORKFLOW.md` (transport, versions),
`docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`, `docs/12_EVALUATION_AND_MONITORING.md`,
`docs/13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md` (recipes against agents), both READMEs,
`docs/CHANGELOG.md`, `.env.example`, and the in-app help.

### 10.7 Not planned

- A drag-and-drop builder, conditions, loops, or chained automations.
- Free agents that run on a schedule.
- Code or web access from automations.
- Automatic changes to documents, permissions, or approved answers.
- Public links to results, delivery to people outside the organization.
- Intervals shorter than one hour. This is not a monitoring system.
- Replacing evaluation schedules or connector schedules.
- A marketplace or user-made recipes.

## 11. Owner decisions

| # | Question | Recommended default | Why |
|---|---|---|---|
| D1 | Rename "Agent tasks" to "Automations"? | Yes, with redirect | People know the word |
| D2 | First release: five automations, or the short version of 10.1? | Five | The weekly change digest is the strongest reason to return |
| D3 | Who may create automations? | Everyone who may use chat, private only; admin types for admins | Same access as chat, only repeated |
| D4 | Budget and limits | Values in section 8, reviewed after four weeks | Safe start; not measured |
| D5 | Sharing in R2 with named people? | Yes, people of the organization only | Teams need it; access is checked per part |
| D6 | May automations send or change things later? | Not before R3 is stable; always with approval | Highest risk, least proven need |
| D7 | Keep text of the previous document version for comparison? | Yes, one earlier version, deleted with the document | Without it "what is different" is not possible; it uses storage |
| D8 | How long to keep results? | 90 days; run records 180 days | Enough to look back one quarter |
| D9 | May admins see names of private automations? | Yes, names but not results | Needed to take over and to control cost; the create card says so |
| D10 | Include automations in an organization export? | Settings only, turned off on arrival, results not included | Access must be checked in the new place |

## 12. Sources

Read in December 2026. Products change; check limits again before relying on them.

| # | Source | Supports |
|---|---|---|
| S1 | [OpenAI, Scheduled tasks in ChatGPT](https://help.openai.com/en/articles/10291617-scheduled-tasks-in-chatgpt) | Create from a conversation, active task limits, actions that may wait for approval, pausing of inactive tasks |
| S2 | [Microsoft, Schedule your most used Copilot prompts](https://support.microsoft.com/en-us/topic/schedule-your-most-used-copilot-prompts-29dfd5fb-211a-4515-88a6-730b8074e489) | "Schedule this" on a prompt; run now, edit, pause, delete |
| S3 | [Kubernetes, CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/) | Idempotent jobs, no overlap, start deadline, only the latest missed start |
| S4 | [cron(8) manual](https://man7.org/linux/man-pages/man8/cron.8.html) | Jobs in the skipped hour run right after it; no double run in the repeated hour |
| S5 | [OWASP LLM06:2025 Excessive Agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/) | Fewest permissions, user context, approval, complete checks, limits |
| S6 | [OWASP Top 10 for Agentic Applications](https://genai.owasp.org/2025-12-09/owasp-top-10-for-agentic-applications-the-benchmark-for-agentic-security-in-the-age-of-autonomous-ai/) | Main risks of agentic systems |
| S7 | [Anthropic, Building effective agents](https://www.anthropic.com/engineering/building-effective-agents) | Predefined workflows before agents, simplest solution first, stopping conditions |
| S8 | [Microsoft 365 message MC1550533](https://mc.merill.net/message/MC1550533) (copy on a third-party site) | 10 active and 50 total schedules per person; tasks wait for approval |
| S9 | [Fitz and others, Batching smartphone notifications can improve well-being](https://scholars.duke.edu/publication/1402953) | Predictable batches help; none at all raises anxiety. Phones only |
| S10 | [Microsoft Research, Guidelines for human-AI interaction design](https://www.microsoft.com/en-us/research/blog/guidelines-for-human-ai-interaction-design) | Correction, explanation, feedback, global controls |
| S11 | [Smashing Magazine, Design guidelines for better notifications](https://www.smashingmagazine.com/2025/07/design-guidelines-better-notifications-ux/) | Low default frequency, summaries, easy pause. Expert opinion |
