import type { ReactElement } from "react";

import { buildCitationExcerptParts } from "@/components/chat/chat-citations";
import type { DocumentChunkPreviewResponse } from "@/lib/api/documents";

export function renderCitationExcerpt(
  value: string | null | undefined,
  options: { compact?: boolean; label: string },
): ReactElement | null {
  if (!value) {
    return null;
  }

  const normalized = value.replace(/\s+/g, " ").trim();
  const excerptParts = buildCitationExcerptParts(normalized, options.compact);
  const containerClassName = options.compact
    ? "border-s-2 border-app-border ps-3"
    : "border-s-2 border-app-accent ps-4";
  const textClassName = options.compact
    ? "text-xs leading-snug text-app-ink"
    : "text-sm leading-relaxed text-app-ink";

  return (
    <div className={containerClassName}>
      <p className="text-app-ink-muted mb-2 text-xs font-semibold">
        {options.label}
      </p>
      <p className={`${textClassName} whitespace-pre-wrap`}>
        {excerptParts.before ? (
          <span className="text-app-ink-muted">{`${excerptParts.before} `}</span>
        ) : null}
        {excerptParts.highlightedPrefix ? (
          <span className="text-app-ink-muted">
            {`${excerptParts.highlightedPrefix} `}
          </span>
        ) : null}
        <mark className="bg-app-accent-soft text-app-ink rounded box-decoration-clone px-1 py-0.5">
          {excerptParts.highlighted}
        </mark>
        {excerptParts.highlightedSuffix ? (
          <span className="text-app-ink-muted">
            {` ${excerptParts.highlightedSuffix}`}
          </span>
        ) : null}
        {excerptParts.after ? (
          <span className="text-app-ink-muted">{` ${excerptParts.after}`}</span>
        ) : null}
      </p>
    </div>
  );
}

export function renderChunkCitationExcerpt(
  chunk: DocumentChunkPreviewResponse | null | undefined,
  citationSnippet: string | null | undefined,
  label: string,
): ReactElement | null {
  if (!chunk?.text) {
    return null;
  }

  const chunkText = chunk.text.replace(/\s+/g, " ").trim();
  const snippet = citationSnippet?.replace(/\s+/g, " ").trim() ?? "";
  if (!chunkText) {
    return null;
  }

  let before = chunkText;
  let highlighted = snippet;
  let after = "";
  if (snippet) {
    const matchIndex = chunkText.toLowerCase().indexOf(snippet.toLowerCase());
    if (matchIndex >= 0) {
      before = chunkText.slice(0, matchIndex);
      highlighted = chunkText.slice(matchIndex, matchIndex + snippet.length);
      after = chunkText.slice(matchIndex + snippet.length);
    } else {
      highlighted = snippet;
    }
  }

  const excerptWindow = 220;
  const maxLength = 900;
  if (before.length + highlighted.length + after.length > maxLength) {
    const center = before.length + Math.floor(highlighted.length / 2);
    const start = Math.max(0, center - excerptWindow);
    const end = Math.min(chunkText.length, center + excerptWindow);
    const windowText = chunkText.slice(start, end);
    const windowIndex = snippet
      ? windowText.toLowerCase().indexOf(snippet.toLowerCase())
      : -1;
    if (windowIndex >= 0) {
      before = windowText.slice(0, windowIndex);
      highlighted = windowText.slice(windowIndex, windowIndex + snippet.length);
      after = windowText.slice(windowIndex + snippet.length);
    } else {
      before = windowText;
      highlighted = snippet || windowText;
      after = "";
    }
  }

  return (
    <div className="border-app-accent border-s-2 ps-4">
      <p className="text-app-ink-muted mb-2 text-xs font-semibold">{label}</p>
      <p className="text-app-ink text-sm leading-relaxed whitespace-pre-wrap">
        <span className="text-app-ink-muted">&ldquo;...</span>
        {before ? (
          <span className="text-app-ink-muted">{` ${before}`}</span>
        ) : null}
        {before ? " " : null}
        <mark className="bg-app-accent-soft text-app-ink rounded box-decoration-clone px-1 py-0.5">
          {highlighted}
        </mark>
        {after ? (
          <span className="text-app-ink-muted">{` ${after}`}</span>
        ) : null}
        <span className="text-app-ink-muted">...&rdquo;</span>
      </p>
    </div>
  );
}
