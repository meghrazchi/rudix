import { useTranslations } from "next-intl";

import {
  citationFreshnessLabel,
  citationProviderLabel,
  conflictStatusLabel,
} from "@/components/chat/chat-citations";
import {
  getFileIcon,
  getFileTypeColorClass,
  isPreviewableFile,
} from "@/components/chat/chat-format";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";

/**
 * Inline chip for a citation marker in a rich answer (R05-12): the citation
 * number, named for screen readers by its source; opens the same preview as
 * the source chips below the answer.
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
      className="mx-0.5 inline-flex h-5 min-w-5 cursor-pointer items-center justify-center rounded-md border border-[#c7c4d8] bg-[#fcfbff] px-1 align-baseline text-[11px] leading-none font-bold text-[#3525cd] transition-colors hover:border-[#3525cd] hover:bg-[#f0ecf9] focus-visible:ring-2 focus-visible:ring-[#3525cd] focus-visible:outline-none disabled:cursor-default"
    >
      {number}
    </button>
  );
}

/** Opens the preview for `citation` with its sibling citations from one document. */
export function openCitationPreview(
  turn: ChatTurn,
  handlers: Pick<ChatTurnHandlers, "previewCitations">,
  citationIndex: number,
): void {
  const citation = turn.response.citations[citationIndex];
  if (!citation) return;
  const siblings = turn.response.citations.filter(
    (c) => c.document_id === citation.document_id,
  );
  handlers.previewCitations(turn.response.message_id, {
    citations: siblings.length > 0 ? siblings : [citation],
    initialIndex: Math.max(0, siblings.indexOf(citation)),
  });
}

export function ChatCitationChips({
  turn,
  handlers,
}: {
  turn: ChatTurn;
  handlers: Pick<ChatTurnHandlers, "previewCitations">;
}) {
  const tc = useTranslations("chat.page");

  return (
    <>
      {turn.response.citations.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {turn.response.citations.map((citation, ci) => {
            const label =
              citation.source_title ??
              citation.filename ??
              tc("documentFallback");
            const ext =
              citation.filename?.split(".").pop()?.toUpperCase() ?? "FILE";
            const freshness = citationFreshnessLabel(citation);
            return (
              <div
                key={`inline:${citation.document_id}:${citation.chunk_id}:${ci}`}
                className="relative flex max-w-[18rem] shrink-0 items-stretch overflow-hidden rounded-xl border border-[#c7c4d8] bg-[#fcfbff] transition-colors hover:border-[#3525cd] hover:bg-[#f0ecf9]"
              >
                <button
                  type="button"
                  onClick={() => {
                    const siblings = turn.response.citations.filter(
                      (c) => c.document_id === citation.document_id,
                    );
                    handlers.previewCitations(turn.response.message_id, {
                      citations: siblings.length > 0 ? siblings : [citation],
                      initialIndex: Math.max(0, siblings.indexOf(citation)),
                    });
                  }}
                  title={label}
                  className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 overflow-hidden px-2.5 py-2 text-left"
                >
                  <span
                    className={`material-symbols-outlined shrink-0 text-[20px] ${getFileTypeColorClass(citation.filename)}`}
                    aria-hidden="true"
                  >
                    {getFileIcon(citation.filename)}
                  </span>
                  <span className="min-w-0 flex-1 overflow-hidden">
                    <span
                      className={`block text-[10px] font-bold uppercase ${getFileTypeColorClass(citation.filename)}`}
                    >
                      {citationProviderLabel(citation)?.toUpperCase() ?? ext}
                    </span>
                    <span className="block truncate text-xs font-bold text-[#1b1b24]">
                      {label}
                    </span>
                    {freshness ? (
                      <span
                        className={`mt-1 inline-flex ${freshness.className}`}
                      >
                        {freshness.label}
                      </span>
                    ) : null}
                    {conflictStatusLabel(citation.conflict_status) ? (
                      <span className="mt-1 inline-flex rounded-full border border-[#e0dced] bg-[#faf9ff] px-1.5 py-0.5 text-[9px] font-semibold text-[#5d58a8] uppercase">
                        {conflictStatusLabel(citation.conflict_status)}
                      </span>
                    ) : null}
                  </span>
                </button>
                {isPreviewableFile(citation.filename) && (
                  <button
                    type="button"
                    aria-label={tc("previewCitation", {
                      filename: citation.filename ?? tc("documentFallback"),
                    })}
                    onClick={() => {
                      const siblings = turn.response.citations.filter(
                        (c) => c.document_id === citation.document_id,
                      );
                      const idx = siblings.indexOf(citation);
                      handlers.previewCitations(turn.response.message_id, {
                        citations: siblings,
                        initialIndex: idx >= 0 ? idx : 0,
                      });
                    }}
                    className="shrink-0 self-center border-l border-[#e4e1ee] px-2 text-[#6a6780] transition-colors hover:bg-[#ede9f9] hover:text-[#3525cd]"
                  >
                    <span
                      className="material-symbols-outlined text-[16px]"
                      aria-hidden="true"
                    >
                      open_in_new
                    </span>
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </>
  );
}
