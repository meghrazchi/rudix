import { useTranslations } from "next-intl";

import {
  citationDisplayTitle,
  citedFileCount,
  citationFreshnessLabel,
  citationProviderLabel,
} from "@/components/chat/chat-citations";
import { getFileTypeLabel } from "@/components/chat/chat-format";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";
import type { ChatCitationResponse } from "@/lib/api/chat";

/**
 * Inline chip for a citation marker in a rich answer (R05-12): the citation
 * number, named for screen readers by its source; opens the same preview as
 * the source list below the answer.
 */
export function CitationMarkerChip({
  number,
  title,
  onOpen,
}: {
  /** One-based citation number, as written in the answer. */
  number: number;
  title: string;
  onOpen?: () => void;
}) {
  const tc = useTranslations("chat.page");
  const label = tc("citationMarker", { number, title });
  return (
    <button
      type="button"
      data-citation-chip={number}
      onClick={onOpen}
      disabled={!onOpen}
      aria-label={label}
      title={label}
      className="app-focus bg-app-accent-soft text-app-accent enabled:hover:bg-app-accent enabled:hover:text-app-on-accent mx-0.5 inline-flex h-5 min-w-5 cursor-pointer items-center justify-center rounded px-1 align-baseline text-[11px] leading-none font-medium transition-colors disabled:cursor-default"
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

/** Numbered sources under an answer; a row opens the cited passage. */
export function ChatCitationChips({
  turn,
  handlers,
}: {
  turn: ChatTurn;
  handlers: Pick<ChatTurnHandlers, "previewCitations">;
}) {
  const tc = useTranslations("chat.page");
  const { citations } = turn.response;
  if (citations.length === 0) return null;

  return (
    <section className="mt-5" aria-label={tc("sourcesMetric")}>
      <h3 className="text-app-ink-muted text-sm font-medium">
        {tc("sourcesMetric")}
        <span className="ms-2 font-normal">
          {tc("sourcesFiles", { count: citedFileCount(citations) })}
        </span>
      </h3>
      <ol className="-mx-2 mt-1">
        {citations.map((citation, index) => {
          const title = citationDisplayTitle(citation, tc("documentFallback"));
          return (
            <li
              key={`inline:${citation.document_id}:${citation.chunk_id}:${index}`}
            >
              <button
                type="button"
                onClick={() => openCitationPreview(turn, handlers, index)}
                className="app-focus hover:bg-app-subtle flex w-full items-baseline gap-3 rounded-lg px-2 py-1.5 text-start text-sm"
              >
                <span className="text-app-ink-subtle w-4 shrink-0 text-end tabular-nums">
                  {index + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span
                    dir="auto"
                    title={title}
                    className="text-app-ink block truncate text-start"
                  >
                    {title}
                  </span>
                  <span className="text-app-ink-muted flex flex-wrap items-center gap-x-2 text-xs">
                    <span>
                      {citationProviderLabel(citation) ??
                        getFileTypeLabel(citation.filename)}
                    </span>
                    {citation.page_number ? (
                      <span>
                        {tc("citationPositionPage", {
                          page: citation.page_number,
                        })}
                      </span>
                    ) : citation.source_section ? (
                      <span dir="auto" className="max-w-full truncate">
                        {citation.source_section}
                      </span>
                    ) : null}
                    <SourceProblem citation={citation} />
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
