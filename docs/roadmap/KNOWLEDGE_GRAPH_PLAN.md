# Knowledge graph: relations between files

Status: implemented on `feat/graph-relations`. Measured offline on generated documents only.
Technical reference: `docs/21_ENTERPRISE_GRAPH_EXTRACTION.md`, "File relations without Neo4j".

## 1. Goal

Answers get more accurate because Rudix knows how files belong together: which one is the
current version, which one changes a contract, which log belongs to a ticket. It works on every
installation without a setting, costs no model call, and does not make an answer more expensive.

## 2. What existed, and what the app used

| Part | State before | Used by default |
|------|--------------|-----------------|
| Entities and entity relations (Neo4j, model calls) | Complete, off | No |
| Document relations: versions, duplicates, folders, references, similarity, co-citation | Complete, stored in Neo4j only | No |
| `GET /documents/{id}/relations`, related documents tab | Answered 503 without Neo4j | No |
| Related documents in chat | Needed Neo4j, the flag `graph_rag`, and a field of the RAG profile | No |
| Agent tools `get_related_documents`, `explain_relation` | Needed Neo4j and `graph_rag` | No |
| Connector metadata (issue links, parents, attachments, canonical links) | Stored with each item, not read by any builder except the folder | No |

So a default installation had no relations at all, and one with Neo4j used them in chat only
after three switches. Nothing in the app told a reader that a cited file has a newer version.

## 3. Can this work without Neo4j?

Yes, for relations between files. The evidence:

- The builders read PostgreSQL only. Neo4j was the place where the result was stored.
- The reads the app needs are short: one hop for chat and the document page, two for the small
  graph, three for "how are these two related", four for a chain of versions. Each step is one
  indexed query on `document_relations`, and the permission filter is applied at every step.
- All numbers in section 5 were measured with PostgreSQL tables only and Neo4j off.

Neo4j still adds what a table does badly: entities, relations between entities, longer walks,
and the relation types that depend on them (`SHARES_ENTITY`, `SIMILAR_TO`, `CO_CITED_WITH`,
collections, folders, topics).

Decision: PostgreSQL is the primary store and the one that is read. Neo4j, when enabled, gets a
copy. When Neo4j is enabled but down, the relations of a document are written to PostgreSQL, its
status is `partial`, and the repair task completes the copy later.

## 4. Defects found

Measured with the benchmark of section 5 on the code before this work.

1. Nothing was visible without Neo4j (section 2).
2. `VERSION_OF` was wrong in all 23 cases it was written: files with one name in different
   folders ("README.txt") became versions of each other, and "Policy v1" and "Policy v2" were not
   recognized, because only identical names counted.
3. 34 of 56 `REFERENCES` were wrong. Standards that look like document numbers ("ISO-27001")
   matched files with that number in the name, and a document could refer to its own title.
4. Words that announce a reference ("see", "refer to") were English only. File names with spaces
   or with other endings than PDF, DOCX and TXT were not found.
5. A reference was lost when the named file was uploaded after the file that names it.
6. "This replaces X" and "Amendment to X" were not read.
7. Links copied for one item in two forms (`/edit`, `/view?usp=sharing`) did not match.
8. A sync read up to 20,000 file names of the organization to match one document.
9. An old and a current version stood side by side in the context, in 59 percent of the
   questions about a changed value with the old one first.
10. `test_graph_failure_leaves_the_document_indexed` failed after other tests: a graph test file
    left a fake driver in the client module. Fixed in that file.

## 5. Measurement

`backend/scripts/graph_relations_benchmark.py`: 483 generated documents (651 chunks) in two
organizations and six languages with known relations, and 232 questions. Among them: policies in
two versions with a copy, a checklist that names the policy, contracts with an amendment, guides
that say what they replace, quarterly reports (never versions), tickets with a log and links,
chat threads that link a file, orders and invoices with one number, one file name in many
folders, standards that look like numbers, and ordinary words that equal a title. "Before" is the
old code with an in-memory stand-in for Neo4j, so its best case. No model and no network.

### Relations

| Kind | Found before | Found after |
|------|--------------|-------------|
| Newer version (by name) | 0 of 32 | 32 of 32 |
| Replacement (stated in the text) | 0 of 24 | 24 of 24 |
| Copy | 32 of 32 | 32 of 32 |
| Amendment | 0 of 24 | 24 of 24 |
| Reference by quoted title, link or ticket number | 0 of 72 | 72 of 72 |
| Reference by exact title or file name | 22 of 48 | 48 of 48 |
| Reference in plain prose, no quotes | 0 of 48 | 32 of 48 |
| File attached to a ticket | 0 of 24 | 24 of 24 |
| Ticket linked to a ticket | 0 of 24 | 24 of 24 |
| Same order number | 0 of 24 | 24 of 24 |

| Relation type | Correct before | Correct after |
|---------------|----------------|---------------|
| `REFERENCES` | 22 of 56 | 176 of 176 |
| `VERSION_OF` | 0 of 23 | 32 of 32 |
| `DUPLICATE_OF` | 32 of 32 | 32 of 32 |
| `SUPERSEDES`, `AMENDS`, `PART_OF`, `SHARES_IDENTIFIER` | none written | 24 of 24 each |

Relations between organizations: 0. Documents shown to a person who may not read them (every
second document hidden): 0. The 16 missing references are the Arabic and Persian ones in plain
prose: without capitals nothing marks a title, and guessing would add wrong relations.

### Answer context

Hybrid search over the generated chunks, five chunks per question, before the prompt.

| Measure | Without relations | Old expansion, switched on | Now |
|---------|-------------------|----------------------------|-----|
| Mean reciprocal rank of the right document | 0.706 | 0.706 | 0.812 |
| Right document in the context | 0.89 | 0.89 | 0.98 |
| All needed documents in the context | 0.88 | 0.88 | 0.98 |
| Outdated text before the current one | 0.59 | 0.59 | 0.00 |
| Tokens per question, mean | 1633 | 1636 | 1281 |
| Tokens per question, largest | 1945 | 2086 | 1889 |

| Question | Right document, without | Now |
|----------|-------------------------|-----|
| What does the log of ticket X say (attachment) | 0.17 | 0.79 |
| A file linked in a chat thread | 0.79 | 1.00 |
| Order and invoice, both needed | 0.92 | 1.00 |
| Old version, asked for by number | 1.00 | 1.00 |

With another seed (21) relation recall and precision are identical, and the values with
relations differ by at most 0.04 (rank 0.815, 1289 tokens, outdated first 0.00).

### Unseen sentences

The author wrote both the corpus and the rules, so a perfect score there proves little. Two
sets of sentences were therefore written without looking at the rules:

- Set 1 (27 sentences) found 12 of 27 names. That exposed defect 4 for unquoted titles and led
  to the lookup by title beginnings. The rules were then changed, so this set is no longer unseen.
- Set 2 (23 sentences), after that change: 20 of 23 names found. Of 10 sentences that say
  "replaces" or "amends", 5 were understood, and all 3 traps ("She replaces Tom, who wrote the
  Project Charter") were wrongly read as a replacement. The rule now needs a sentence about the
  document itself with the name right after the verb: 0 of 3 traps, 8 of 10 understood. This
  last figure is on sentences the rule was corrected with.

Expect real documents to land nearer to set 2 than to the tables above.

## 6. Use cases, by effect on answers

| # | Use case | State |
|---|----------|-------|
| 1 | The current version answers, not the replaced one, and the reader is told | Done |
| 2 | A file attached to a ticket, mail or page is found with it | Done |
| 3 | A document named or linked by another joins when the question needs it | Done |
| 4 | A contract and its amendment stand together | Done; the search found both already here |
| 5 | Two documents with one order or case number are read together | Done |
| 6 | Copies do not use up the context | Done |
| 7 | Related files on the document page and beside the answer | Done |
| 8 | "What is related to X" in agent tasks | Tool works without Neo4j; still behind `graph_rag` |
| 9 | Stale content | Uses the existing trust status and review dates; no new rule |
| 10 | Conflicts between sources | Existing detection; a replaced source no longer enters as a conflict once it leaves the context |
| 11 | "What else mentions X" for people, products, places | Needs entities, so Neo4j |
| 12 | Names of one entity in several spellings and languages | Not started, needs Neo4j and a live model |
| 13 | Automations that start on "a new version exists" | Data is there; belongs to the automations plan |

## 7. Design

**Tables** (migration `20261228_0002`, additive, strict row security):

- `document_relations`: one row per relation with type, both documents, source, confidence, and
  small properties (the words that prove it, the page).
- `document_link_keys`: hashes of what a document is called and what it names. Names and mentions
  meet in one index, whichever file came first.
- `document_references.intent`: `replaces`, `replaced_by`, or `amends`.

**Relations and where they come from:**

| Type | Evidence |
|------|----------|
| `SUPERSEDES` | An admin set it, or the text says "this replaces X" |
| `VERSION_OF` | Version word and number in the name; or one name with mostly the same sentences |
| `AMENDS` | The text says it amends X |
| `DUPLICATE_OF`, `NEAR_DUPLICATE_OF` | Checksum; shared content |
| `REFERENCES` | Link, file name, title (quoted, after "see", or in prose), document number, links the source records |
| `PART_OF` | The connector item is a child of another item: attachment, reply, comment |
| `SHARES_IDENTIFIER` | One rare number in both; numbers in more than 8 files say nothing and are dropped |

Order of upload does not matter: a new name queues the documents that already mention it.
Documents indexed before the upgrade are filled in by the repair task, newest first,
`GRAPH_RELATIONS_CATCH_UP_BATCH_SIZE` (500) per run.

**In chat** (`domains/chat/services/relation_context.py`), after ranking and never with more
tokens than ranking selected:

1. The newest readable version takes the place of the old text. The old text leaves only when
   both files have one owner or a person set the link. Otherwise it stays behind the newer one,
   so nobody can hide a document by uploading a "newer version" of it. A question about the past
   or about a difference changes nothing.
2. The same passage from a copy is left out.
3. An amendment, attachment, linked file or file with the same number may take the place of the
   weakest chunk, at most twice, when it covers words of the question nothing else covers.

**Security.** Every query names the organization. A related document is used only when it is
indexed, in the scope of the question, readable for this person (including the permissions of
the connected source), and not held back by AI Protect. The check runs at every step of a walk:
an unreadable document is not passed through, and no reason, count or title tells that it
exists. Tests cover each case. Document text can only create a relation, never an instruction.

**For the reader.** One line under the answer: "The answer uses Rules v2.pdf, the newer version
of Rules v1.pdf", or the related files used with the reason. The document page lists related
files. No setting, no new page.

## 8. Defaults

| Setting | Default | Why |
|---------|---------|-----|
| `DOCUMENT_RELATIONS_ENABLED` | `true` | Correct relations, no model call, no Neo4j |
| `CHAT_RELATION_CONTEXT_ENABLED` | `true` | Better on every measured line, fewer tokens |
| `ENTERPRISE_GRAPH_ENABLED` | `false` | Needs Neo4j; entities need model calls |
| `graph_document_expansion` (RAG profile) | `false` | Added tokens and no quality here; when on, it replaces the new step |
| `graph_rag` flag for the agent tool | unchanged | Not measured |

Cost: 40 to 160 ms per document in the background on the test machine (SQLite, by load), no added wait for indexing.
In chat: one query for the relations of the sources, and one more per version step.

## 9. Rollout and rollback

1. Run the migration. It adds two empty tables and one empty column.
2. Workers that serve the graph queue have to run. The default worker does.
3. The repair task fills in old documents. `GET /admin/graph/relations/status` shows the rest as
   `not_synced`.
4. To stop using relations in chat, set `CHAT_RELATION_CONTEXT_ENABLED=false`; to stop building
   them, set `DOCUMENT_RELATIONS_ENABLED=false`. Both tables can be dropped by the downgrade and
   built again.

## 10. Not proven

- No answer of a real model was scored. The numbers are about the context a model gets.
- A hashed bag of words stands in for the embedding model. A real one may find more by itself,
  so the gain can be smaller.
- Fewer tokens come from copies and replaced files leaving the context. The generated set has many
  of them; an organization with few will see little change in tokens.
- Real documents have untidier names. Section 5 says how unseen sentences did.
- `SIMILAR_TO` and entities were not measured; they were not changed.
- Speed on PostgreSQL with a large organization was not measured, only the queries and their
  indexes were reviewed.

## 11. Not done, and why

- Arabic and Persian titles in plain prose: no reliable sign, see section 5.
- One-word titles in prose ("Reisekostenrichtlinie") without "siehe": they equal ordinary words.
- Entity merging across languages: needs Neo4j and a live model to measure.
- A setting per relation type: nobody should have to configure this.

## 12. Next steps

1. Run the nightly evaluation with a live model with `CHAT_RELATION_CONTEXT_ENABLED` on and off,
   and record both here.
2. Measure the agent tool, then decide on its default.
3. Offer "a newer version exists" as a start for automations.
