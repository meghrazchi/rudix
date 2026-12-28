import { useTranslations } from "next-intl";

import {
  citationCopyText,
  citationFreshnessLabel,
  citationProviderLabel,
} from "@/components/chat/chat-citations";
import { formatDate } from "@/components/chat/chat-format";
import type { CitationPanelController } from "@/components/chat/hooks/useCitationPanel";
import { CitedPassage } from "@/components/citations/CitedPassage";
import { Button, buttonClass } from "@/components/ui/Button";
import type { ChatCitationResponse } from "@/lib/api/chat";
import { getApiErrorMessage } from "@/lib/api/errors";
import { copyToClipboard } from "@/lib/export-utils";

/** One opened source: the file, the cited sentence marked in it, the way to the file. */
export function CitationDetails({
  panel,
  citation,
  onOpenDetails,
}: {
  panel: CitationPanelController;
  citation: ChatCitationResponse;
  /** Shows how the source was found; only for people who maintain Rudix. */
  onOpenDetails?: () => void;
}) {
  const tc = useTranslations("chat.page");
  const tf = useTranslations("chat.citationPreview.freshness");
  const {
    showPreviewCitation,
    copiedCitationKey,
    setCopiedCitationKey,
    citationDownloadMutation,
    activePreviewCitationKey,
    activePreviewCitationTitle,
    activePreviewCitationSourceHref,
    isActivePreviewCitationSourceExternal,
    relatedPreviewCitations,
  } = panel;

  // Both are set as long as a source is open.
  const title = activePreviewCitationTitle!;
  const sourceHref = activePreviewCitationSourceHref!;
  const provider = citationProviderLabel(citation);
  const freshness = citationFreshnessLabel(citation);
  const place = citation.page_number
    ? tc("citationPositionPage", { page: citation.page_number })
    : (citation.source_section ?? null);
  // The passage names its place itself, with the number of pages.
  const facts = [provider, citation.chunk_id ? null : place].filter(Boolean);
  const openLabel =
    isActivePreviewCitationSourceExternal && provider
      ? tc("citationOpenIn", { provider })
      : tc("citationOpenSource");

  function copyQuote() {
    void copyToClipboard(citationCopyText(citation, title, place)).then(() => {
      setCopiedCitationKey(activePreviewCitationKey);
      window.setTimeout(() => setCopiedCitationKey(null), 1800);
    });
  }

  return (
    <>
      <div className="rudix-chat-scrollbar flex-1 space-y-5 overflow-y-auto px-4 pb-6">
        <header>
          <h2
            data-panel-title
            tabIndex={-1}
            className="text-app-ink text-base leading-snug font-semibold break-words outline-none"
          >
            <bdi>{title}</bdi>
          </h2>
          {facts.length > 0 || freshness?.key ? (
            <p className="text-app-ink-muted mt-1 flex flex-wrap gap-x-3 text-sm">
              {facts.map((fact) => (
                <bdi key={fact}>{fact}</bdi>
              ))}
              {freshness?.key ? (
                <span
                  className={
                    freshness.problem === "danger"
                      ? "text-app-danger"
                      : "text-app-warning"
                  }
                >
                  {tf(freshness.key)}
                </span>
              ) : null}
            </p>
          ) : null}
        </header>

        {citation.chunk_id ? (
          <CitedPassage
            documentId={citation.document_id}
            chunkId={citation.chunk_id}
            start={citation.start_offset}
            end={citation.end_offset}
            snippet={citation.text_snippet}
            page={citation.page_number}
          />
        ) : citation.text_snippet ? (
          <blockquote
            dir="auto"
            className="border-app-border text-app-ink border-s-2 ps-4 text-start text-sm leading-relaxed"
          >
            {citation.text_snippet}
          </blockquote>
        ) : null}

        {citation.source_last_synced_at ? (
          <p className="text-app-ink-muted text-xs">
            {tc("citationSynced", {
              date: formatDate(citation.source_last_synced_at),
            })}
          </p>
        ) : null}

        {relatedPreviewCitations.length > 0 ? (
          <section>
            <h3 className="text-app-ink-muted mb-1 text-sm font-medium">
              {tc("citationOtherFindings")}
            </h3>
            <ul className="-mx-2">
              {relatedPreviewCitations.map(({ citation: other, index }) => (
                <li key={index}>
                  <button
                    type="button"
                    onClick={() => showPreviewCitation(index)}
                    className="app-focus hover:bg-app-subtle w-full rounded-lg p-2 text-start text-sm"
                  >
                    <span className="text-app-ink-muted text-xs">
                      {tc("sourceNumber", { number: index + 1 })}
                      {other.page_number
                        ? ` · ${tc("citationPositionPage", { page: other.page_number })}`
                        : null}
                    </span>
                    {other.text_snippet ? (
                      <span
                        dir="auto"
                        className="text-app-ink line-clamp-2 text-start"
                      >
                        {other.text_snippet}
                      </span>
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {onOpenDetails ? (
          <button
            type="button"
            onClick={onOpenDetails}
            className="app-focus text-app-ink-muted rounded text-xs hover:underline"
          >
            {tc("citationTechnicalDetails")}
          </button>
        ) : null}
      </div>

      <div className="border-app-border space-y-2 border-t p-4">
        {citationDownloadMutation.isError ? (
          <p role="alert" className="text-app-danger text-sm">
            {getApiErrorMessage(citationDownloadMutation.error)}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          {isActivePreviewCitationSourceExternal ? (
            <a
              href={sourceHref}
              target="_blank"
              rel="noopener noreferrer"
              className={buttonClass("primary", "sm")}
            >
              {openLabel}
            </a>
          ) : (
            <Button variant="primary" size="sm" href={sourceHref}>
              {openLabel}
            </Button>
          )}
          <Button size="sm" onClick={copyQuote}>
            {copiedCitationKey === activePreviewCitationKey
              ? tc("citationCopied")
              : tc("citationCopyQuote")}
          </Button>
          <Button
            size="sm"
            disabled={citationDownloadMutation.isPending}
            onClick={() => citationDownloadMutation.mutate(citation)}
          >
            {citationDownloadMutation.isPending
              ? tc("citationDownloading")
              : tc("citationDownload")}
          </Button>
        </div>
      </div>
    </>
  );
}
