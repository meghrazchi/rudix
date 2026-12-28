import { useState } from "react";

import { useTranslations } from "next-intl";

import {
  citationDisplayTitle,
  citedFileCount,
  citationFreshnessLabel,
  citationProviderLabel,
} from "@/components/chat/chat-citations";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";
import type { ChatCitationResponse } from "@/lib/api/chat";

/** Sources shown before "Show all"; more would push the next question away. */
const SHOWN_SOURCES = 4;
const NUMBER_CLASS =
  "bg-app-accent-soft text-app-accent inline-flex h-5 min-w-5 items-center justify-center rounded px-1 text-[11px] leading-none font-medium tabular-nums transition-colors";

/**
 * Number of a source behind the sentence it supports (R05-12), named for
 * screen readers by its file; opens the same passage as the list below the
 * answer. `useCitationLinks` marks the number and its source together.
 */
export function CitationMarkerChip({
  number,
  title,
  quote,
  onOpen,
}: {
  /** One-based citation number, as written in the answer. */
  number: number;
  title: string;
  /** The cited sentence, shown when the pointer rests on the number. */
  quote?: string | null;
  onOpen?: () => void;
}) {
  const tc = useTranslations("chat.page");
  const label = tc("citationMarker", { number, title });
  return (
    <button
      type="button"
      data-citation-chip={number}
      data-citation-number={number}
      onClick={onOpen}
      disabled={!onOpen}
      aria-label={label}
      title={quote ? `${title}\n${quote}` : label}
      className={`app-focus enabled:hover:bg-app-accent enabled:hover:text-app-on-accent data-linked:bg-app-accent data-linked:text-app-on-accent data-open:bg-app-accent data-open:text-app-on-accent relative mx-0.5 cursor-pointer align-baseline after:absolute after:-inset-1 disabled:cursor-default ${NUMBER_CLASS}`}
    >
      {number}
    </button>
  );
}

/** Opens the preview for one citation, among all citations so its number stays the same. */
export function openCitationPreview(
  turn: ChatTurn,
  handlers: Pick<ChatTurnHandlers, "previewCitations">,
  citationIndex: number,
): void {
  const { citations } = turn.response;
  if (!citations[citationIndex]) return;
  handlers.previewCitations(turn.response.message_id, {
    citations,
    initialIndex: citationIndex,
  });
}

/** Only what a reader has to know before trusting the source. */
function SourceProblem({ citation }: { citation: ChatCitationResponse }) {
  const tt = useTranslations("chat.trustPanel");
  const tf = useTranslations("chat.citationPreview.freshness");
  const freshness = citationFreshnessLabel(citation);
  const conflicting = citation.conflict_status === "conflicting";
  if (!conflicting && !freshness?.key) return null;
  const danger = conflicting || freshness?.problem === "danger";
  return (
    <span className="text-app-ink inline-flex items-center gap-1.5">
      <span
        aria-hidden="true"
        className={`h-1.5 w-1.5 rounded-full ${danger ? "bg-app-danger" : "bg-app-warning"}`}
      />
      {[
        conflicting ? tt("badge.conflicting") : null,
        freshness?.key ? tf(freshness.key) : null,
      ]
        .filter(Boolean)
        .join(", ")}
    </span>
  );
}

/** The files an answer rests on: name, place, and the sentence itself. */
export function ChatCitationChips({
  turn,
  handlers,
}: {
  turn: ChatTurn;
  handlers: Pick<ChatTurnHandlers, "previewCitations">;
}) {
  const tc = useTranslations("chat.page");
  const [showAll, setShowAll] = useState(false);
  const { citations } = turn.response;
  if (citations.length === 0) return null;
  // Hiding a single source would save nothing.
  const collapsed = !showAll && citations.length > SHOWN_SOURCES + 1;
  const shown = collapsed ? citations.slice(0, SHOWN_SOURCES) : citations;

  return (
    <section className="mt-5" aria-label={tc("sourcesMetric")}>
      <h3 className="text-app-ink-muted text-sm font-medium">
        {tc("sourcesMetric")}
        <span className="ms-2 font-normal">
          {tc("sourcesFiles", { count: citedFileCount(citations) })}
        </span>
      </h3>
      <ol className="-mx-2 mt-1">
        {shown.map((citation, index) => {
          const title = citationDisplayTitle(citation, tc("documentFallback"));
          const provider = citationProviderLabel(citation);
          const place = citation.page_number
            ? tc("citationPositionPage", { page: citation.page_number })
            : citation.source_section;
          return (
            <li
              key={`inline:${citation.document_id}:${citation.chunk_id}:${index}`}
            >
              <button
                type="button"
                data-citation-number={index + 1}
                onClick={() => openCitationPreview(turn, handlers, index)}
                className="app-focus group hover:bg-app-subtle data-linked:bg-app-subtle data-open:bg-app-accent-soft flex w-full items-start gap-3 rounded-lg px-2 py-2 text-start text-sm"
              >
                <span
                  className={`group-data-linked:bg-app-accent group-data-linked:text-app-on-accent group-data-open:bg-app-accent group-data-open:text-app-on-accent mt-px shrink-0 ${NUMBER_CLASS}`}
                >
                  {index + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-baseline gap-x-2">
                    <span
                      title={title}
                      className="text-app-ink max-w-full truncate font-medium"
                    >
                      <bdi>{title}</bdi>
                    </span>
                    {place ? (
                      <span className="text-app-ink-muted max-w-full truncate text-xs">
                        <bdi>{place}</bdi>
                      </span>
                    ) : null}
                    {provider ? (
                      <span className="text-app-ink-muted text-xs">
                        <bdi>{provider}</bdi>
                      </span>
                    ) : null}
                    <span className="text-xs">
                      <SourceProblem citation={citation} />
                    </span>
                  </span>
                  {citation.text_snippet ? (
                    <span
                      dir="auto"
                      className="text-app-ink-muted mt-0.5 line-clamp-2 text-start"
                    >
                      {citation.text_snippet}
                    </span>
                  ) : null}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
      {collapsed ? (
        <button
          type="button"
          onClick={() => setShowAll(true)}
          className="app-focus text-app-accent mt-1 rounded text-sm hover:underline"
        >
          {tc("sourcesShowAll", { count: citations.length })}
        </button>
      ) : null}
    </section>
  );
}
