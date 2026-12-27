import type { ChatCitationResponse } from "@/lib/api/chat";

export function getCitationScore(
  citation: ChatCitationResponse,
): number | null {
  return (
    citation.rerank_score ?? citation.similarity_score ?? citation.score ?? null
  );
}

export function citationOrdinal(index: number): string {
  return `CIT-${String(index + 1).padStart(2, "0")}`;
}

/** One citation marker found in answer text (R05-12). */
export type CitationMarkerMatch = {
  /** Offset of the opening bracket. */
  start: number;
  /** Offset just after the closing bracket. */
  end: number;
  /** Zero-based positions in the turn's citation list, in marker order. */
  indices: number[];
};

// "[1]", "[1, 3]", "[CIT-01]" (the ordinal citationOrdinal prints). Up to
// three digits per number; anything else in the brackets is not a marker.
const CITATION_MARKER_PATTERN =
  /\[((?:CIT-)?\d{1,3}(?:\s*,\s*(?:CIT-)?\d{1,3})*)\]/gi;

/**
 * Citation markers in `text` that point at one of `citationCount` citations.
 * A bracket whose numbers are not all between 1 and `citationCount` is not a
 * marker and stays text, so a stray "[2024]" or "[0]" never becomes a chip.
 */
export function findCitationMarkers(
  text: string,
  citationCount: number,
): CitationMarkerMatch[] {
  if (citationCount <= 0 || !text.includes("[")) return [];
  const matches: CitationMarkerMatch[] = [];
  for (const found of text.matchAll(CITATION_MARKER_PATTERN)) {
    const numbers = found[1]
      .split(",")
      .map((part) => Number.parseInt(part.trim().replace(/^CIT-/i, ""), 10));
    if (numbers.some((n) => !(n >= 1 && n <= citationCount))) continue;
    matches.push({
      start: found.index,
      end: found.index + found[0].length,
      indices: numbers.map((n) => n - 1),
    });
  }
  return matches;
}

export function citationDisplayTitle(
  citation: ChatCitationResponse,
  fallback: string,
): string {
  return citation.source_title ?? citation.filename ?? fallback;
}

export function citationCopyText(
  citation: ChatCitationResponse,
  label: string,
  title: string,
): string {
  return [
    `${label}: ${title}`,
    citation.page_number
      ? `Page: ${citation.page_number}`
      : citation.source_section
        ? `Section: ${citation.source_section}`
        : null,
    citation.text_snippet ? `Excerpt: ${citation.text_snippet}` : null,
  ]
    .filter((line): line is string => Boolean(line))
    .join("\n");
}

/** Number of different files among the citations of an answer. */
export function citedFileCount(citations: ChatCitationResponse[]): number {
  return new Set(citations.map((citation) => citation.document_id)).size;
}

export function buildCitationDocumentHref(
  citation: ChatCitationResponse,
): string {
  const params = new URLSearchParams();
  if (citation.chunk_id) {
    params.set("chunk_id", citation.chunk_id);
  }
  if (citation.page_number != null) {
    params.set("page", String(citation.page_number));
  }
  if (citation.start_offset != null && citation.end_offset != null) {
    params.set("start", String(citation.start_offset));
    params.set("end", String(citation.end_offset));
  }
  params.set("back", "/chat");

  return `/documents/${encodeURIComponent(citation.document_id)}?${params.toString()}`;
}

export function getCitationSourceHref(citation: ChatCitationResponse): string {
  return (
    citation.source_deep_link ??
    citation.source_url ??
    buildCitationDocumentHref(citation)
  );
}

export function isExternalHref(href: string): boolean {
  return /^https?:\/\//i.test(href);
}

export function toAbsoluteBrowserHref(href: string): string {
  if (typeof window === "undefined") {
    return href;
  }
  return new URL(href, window.location.origin).toString();
}

export function citationProviderLabel(
  citation: ChatCitationResponse,
): string | null {
  return citation.source_provider_label ?? citation.source_provider ?? null;
}

/** How current a source is; `problem` is null when nothing is wrong. */
export type CitationFreshness = {
  /** Key below `chat.citationPreview.freshness`; null for other states. */
  key: "expired" | "stale" | "unreviewed" | "archived" | null;
  /** English fallback, or the state as the server names it. */
  label: string;
  problem: "danger" | "warning" | null;
};

export function citationFreshnessLabel(
  citation: ChatCitationResponse,
): CitationFreshness | null {
  const status = citation.doc_review_status ?? null;
  if (citation.doc_expired_warning || status === "expired") {
    return { key: "expired", label: "Expired", problem: "danger" };
  }
  if (status === "stale") {
    return { key: "stale", label: "Stale", problem: "warning" };
  }
  if (status === "needs_review") {
    return { key: "unreviewed", label: "Needs review", problem: "warning" };
  }
  if (status === "archived") {
    return { key: "archived", label: "Archived", problem: "warning" };
  }
  if (citation.doc_review_status || citation.source_trust_status) {
    return {
      key: null,
      // Without a review status, the condition above implies a trust status.
      label: (status ?? citation.source_trust_status!).replaceAll("_", " "),
      problem: null,
    };
  }
  return null;
}
