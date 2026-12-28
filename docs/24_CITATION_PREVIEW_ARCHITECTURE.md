# Citation Preview Architecture

This document describes the citation preview drawer used in chat, shared-answer, document-detail, and knowledge-card surfaces.

## Purpose

The preview drawer helps users inspect evidence without leaving the current workflow. It is designed to be:

- Accessible by keyboard and screen readers.
- Fast enough to open without blocking chat interaction.
- Safe to observe through telemetry without leaking document text.
- Extensible for future connector-backed sources and additional file types.

## End-to-End Flow

1. A user clicks a citation chip or citation card.
2. The frontend opens the shared `CitationPreviewDrawer`.
3. The drawer shows the file name, the page and the stored quote immediately from the chat payload.
4. The drawer fetches permission-filtered document detail from `GET /documents/{document_id}`.
5. The response is used to resolve source links, ownership metadata, freshness state, and document-level warnings.
6. The drawer loads the cited passage from `GET /documents/{document_id}/chunks/{chunk_id}/passage` and shows it marked in its text and, for a PDF, on its page. If that fails it shows the quote stored with the citation, unmarked.
7. The drawer emits safe observability events for open, load failure, permission denial, source missing, and external-link clicks.

## From the Answer to the Marked Passage

1. **Quote** (`citation_service.py`, `quote_finder.py`). The model names chunks only. The quote is
   a passage of the chunk: what the model or the answer quotes, else the sentences that share the
   most words with the answer (rare words and numbers count more). Without a clear winner the
   citation has no offsets.
2. **Page** (`application/chat/citation_places.py`, `text_anchor.py`). The quote is looked up in the
   stored page texts, or through `document_chunks.source_regions` when the chunk has them. The
   comparison ignores line breaks, hyphenation, ligatures, accents, case, and bidi marks. A passage
   that occurs several times is told apart by the text around it.
3. **Marks** (`application/documents/passage.py`, `page_render.py`). The page is drawn in a child
   process and the quote is looked up among the words of its text layer: one box per line, on both
   pages when it runs over a page break.
4. **Honest fallback.** A scan without a text layer gets the stored boxes of the chunk (`area`).
   When the place is not certain, nothing is marked and the drawer says so.

`source_regions` is a JSON list with one entry per page:
`{"page": 3, "start": 120, "end": 560, "boxes": [[x0, y0, x1, y1]]}`; `start` and `end` are offsets
in `document_pages.text`, boxes are fractions of the page. It is optional: documents that were not
indexed again have none.

Known limits: exact marks on scans need word boxes from OCR, which are not stored. A reindex
replaces the chunks, so citations of older answers lose their passage.

`backend/scripts/citation_evidence_benchmark.py` measures file, page, and passage on generated
documents without calling a model.

## In the Chat

- **Number at the sentence.** Answers come without markers. A statement the server verified
  (`trust_metadata.grounded_verification.claims`, supported or partly supported) that is found word
  for word in the answer gets the number of its citation (`chat-sentence-links.ts`). A statement
  that is not found gets none; nothing is guessed.
- **Both directions.** Pointing at or focusing a number marks its row in the list of sources and
  the other way round, and the open source stays marked (`useCitationLinks.ts`, attributes only, no
  render). A row shows file, page or section, and the sentence itself.
- **Passage first.** The panel (`EvidenceAside.tsx`, `CitationDetails.tsx`) shows the stored
  quote at once and the marked passage when it arrives; resting 120 ms on a source loads it ahead.
  The file name takes the focus, "Back to the answer" and Escape return it, and "Open the file"
  comes back to the same chat.
- **Plain words.** Scores, ids, OCR and index data are left out. Admins and users in developer mode reach them through
  "Technical details" and the technical view of "Can I rely on this?".

## File Counts

- "Cited in this answer": distinct documents among the citations.
- "Found by the search": distinct documents among the retrieved chunks
  (`retrieved_document_count`), saved with the trust metadata.
- Library and collection counts leave out deleted documents and documents the user may not list.
  Failed documents and duplicates that were kept are files in the library and are counted; the
  versions of one document count once.
- Selected roots of a connector are folders or projects, not files, and are never added to a
  document count.

## Frontend Components

- `frontend/src/components/citations/CitedPassageView.tsx`
  - The passage with its place, mark, and page. Loaded on first use through `CitedPassage.tsx`, so
    it is not part of the chat bundle.

- `frontend/src/components/chat/DocumentPreviewModal.tsx`
  - Shared drawer implementation, for shared answers and document pages. The chat uses its own panel.
  - Handles focus management, arrow-key navigation, Escape-to-close, truncation, and error states.
  - Holds all citations of the answer, so its position is the number shown in the answer.
- `frontend/src/components/chat/SharedAnswerPage.tsx`
  - Opens the drawer from shared answers.
- `frontend/src/components/chat/AnswerTrustPanel.tsx`
  - Opens the drawer from trust-panel citations.
- `frontend/src/components/documents/DocumentDetailPage.tsx`
  - Reuses the same drawer for document detail evidence inspection.

## API Contract

The preview drawer depends on the document detail API contract documented in [docs/07_API_DESIGN.md](./07_API_DESIGN.md) and the document detail endpoint used for citation enrichment.

Key response fields consumed by the drawer:

- `document_title` / `filename`
- `document_type` / `file_type`
- `document_owner_email` / `document_owner_display_name`
- `document_version_label`
- `document_last_updated_at`
- `document_last_indexed_at`
- `source_provider_label`
- `source_url`
- `source_link_allowed`
- `source_last_synced_at`
- `source_trust_status`
- `doc_review_status`
- `doc_last_updated_at`
- `doc_ocr_quality_status`

The drawer must treat the response as permission-filtered. If the API returns `403`, `404`, `409`, or `410`, the drawer shows a safe fallback state rather than attempting to infer hidden source content.

## Permission Behavior

Permission enforcement remains backend-owned.

- Document access is resolved before preview data is returned.
- Connector ACLs determine whether external source links are shown.
- Uploaded documents fall back to the internal Rudix document route when no external source link is available.
- When the source is unavailable, the UI must not leak source text, hidden URLs, or document content beyond the safe snippet already present in the citation payload.

The drawer distinguishes:

- `403` permission denied
- `404` source missing or inaccessible
- `409` citation not indexed or stale
- `410` deleted or retained under policy

## Observability

The drawer emits safe client-side events through the standard analytics layer and frontend breadcrumbs.

Tracked events:

- `feature.chat.citation_preview_opened`
- `feature.chat.citation_preview_load_failed`
- `feature.chat.citation_preview_permission_denied`
- `feature.chat.citation_preview_source_missing`
- `feature.chat.citation_preview_external_link_clicked`

These events intentionally carry only identifiers and state flags. They do not include raw document snippets, full document text, or source URLs.

## Performance Safeguards

- The drawer fetches document detail only when opened.
- The fetch is abortable so closing the drawer cancels in-flight work.
- One citation is rendered and loaded at a time.
- Snippets are truncated before rendering.
- Loading indicators respect reduced-motion preferences.

## Test Fixtures

The regression suite uses the following fixtures and patterns:

- `frontend/src/components/chat/tests/DocumentPreviewModal.test.tsx`
  - accessibility smoke checks
  - arrow-key navigation
  - external-link telemetry
  - request cancellation
  - fallback states for permission denied, source missing, and server errors
- `backend/tests/test_citation_preview_api_f319.py`
  - API contract and permission behavior
- `backend/tests/test_analytics_api.py`
  - safe analytics event acceptance for citation preview events

When adding a new connector or file type:

1. Extend the backend preview contract first.
2. Add a safe test fixture with the new source metadata.
3. Update the frontend drawer to label the source clearly and keep the same fallback semantics.
4. Add a regression test for the new permission or source-state path.
