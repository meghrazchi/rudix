import { useTranslations } from "next-intl";

import {
  citationDisplayTitle,
  citationFreshnessLabel,
  citationOrdinal,
  citationProviderLabel,
} from "@/components/chat/chat-citations";
import {
  formatDate,
  formatScorePercent,
  getFileTypeLabel,
} from "@/components/chat/chat-format";
import {
  renderChunkCitationExcerpt,
  renderCitationExcerpt,
} from "@/components/chat/citation-excerpts";
import { Button } from "@/components/ui/Button";
import type { CitationPanelController } from "@/components/chat/hooks/useCitationPanel";
import { citationCopyText } from "@/components/chat/chat-citations";
import type { ChatCitationResponse } from "@/lib/api/chat";
import { copyToClipboard } from "@/lib/export-utils";

export function CitationDetails({
  panel,
  activePreviewCitation,
}: {
  panel: CitationPanelController;
  activePreviewCitation: ChatCitationResponse;
}) {
  const tc = useTranslations("chat.page");
  const tt = useTranslations("chat.trustPanel");
  const tf = useTranslations("chat.citationPreview.freshness");
  const {
    previewCitationSet,
    setPreviewCitationSet,
    previewCitationIndex,
    activePreviewCitationChunkQuery,
    activePreviewCitationChunk,
    activePreviewCitationTitle,
    activePreviewCitationDocumentHref,
    activePreviewCitationScore,
    relatedPreviewCitations,
  } = panel;

  const freshness = citationFreshnessLabel(activePreviewCitation);
  const position = activePreviewCitation.page_number
    ? tc("citationPositionPage", { page: activePreviewCitation.page_number })
    : activePreviewCitation.chunk_id
      ? tc("citationPositionChunk", {
          chunk: activePreviewCitation.chunk_id.slice(0, 8),
        })
      : null;
  const facts = [
    [tc("citationPositionMetric"), position],
    [
      tc("citationRelevanceMetric"),
      activePreviewCitationScore === null
        ? null
        : formatScorePercent(activePreviewCitationScore),
    ],
  ].filter((fact): fact is [string, string] => fact[1] !== null);

  return (
    <div className="space-y-6">
      <section>
        <h3
          dir="auto"
          className="text-app-ink text-start text-base leading-snug font-semibold break-words"
        >
          {activePreviewCitationTitle}
        </h3>
        <p className="text-app-ink-muted mt-1 flex flex-wrap gap-x-3 text-sm">
          <span>{citationOrdinal(previewCitationIndex)}</span>
          <span>
            {citationProviderLabel(activePreviewCitation) ??
              getFileTypeLabel(activePreviewCitation.filename)}
          </span>
          {freshness ? (
            <span
              className={
                freshness.problem === "danger"
                  ? "text-app-danger"
                  : freshness.problem === "warning"
                    ? "text-app-warning"
                    : undefined
              }
            >
              {freshness.key ? tf(freshness.key) : freshness.label}
            </span>
          ) : null}
        </p>
        <dl className="mt-3 space-y-1 text-sm">
          {facts.map(([term, value]) => (
            <div key={term} className="flex gap-2">
              <dt className="text-app-ink-muted">{term}</dt>
              <dd className="text-app-ink">{value}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section>
        <h3 className="text-app-ink-muted mb-2 text-sm font-medium">
          {tc("citationReferencedContext")}
        </h3>
        {activePreviewCitationChunkQuery.isLoading ? (
          <p className="text-app-ink-muted text-sm">{tc("loadingChunkText")}</p>
        ) : (
          (renderChunkCitationExcerpt(
            activePreviewCitationChunk,
            activePreviewCitation.text_snippet,
            tt("excerpt.chunk"),
          ) ??
          renderCitationExcerpt(activePreviewCitation.text_snippet, {
            label: tt("excerpt.cited"),
          }))
        )}
        {activePreviewCitation.source_section ||
        activePreviewCitation.source_last_synced_at ? (
          <p className="text-app-ink-muted mt-3 flex flex-wrap gap-x-3 text-xs">
            {activePreviewCitation.source_section ? (
              <span>
                {tc("citationSection", {
                  section: activePreviewCitation.source_section,
                })}
              </span>
            ) : null}
            {activePreviewCitation.source_last_synced_at ? (
              <span>
                {tc("citationSynced", {
                  date: formatDate(activePreviewCitation.source_last_synced_at),
                })}
              </span>
            ) : null}
          </p>
        ) : null}
        <div className="mt-4 flex flex-wrap gap-2">
          <Button size="sm" href={activePreviewCitationDocumentHref ?? "#"}>
            {tc("citationFullDocument")}
          </Button>
          <Button
            size="sm"
            onClick={() => {
              void copyToClipboard(
                citationCopyText(
                  activePreviewCitation,
                  citationOrdinal(previewCitationIndex),
                  activePreviewCitationTitle ?? tc("unknownDocument"),
                ),
              );
            }}
          >
            {tc("citationShare")}
          </Button>
        </div>
      </section>

      <section>
        <h3 className="text-app-ink-muted mb-1 text-sm font-medium">
          {tc("citationOtherFindings")}
        </h3>
        {relatedPreviewCitations.length > 0 ? (
          <ul className="-mx-2">
            {relatedPreviewCitations.map(({ citation, index }) => (
              <li
                key={`related:${citation.document_id}:${citation.chunk_id}:${index}`}
              >
                <button
                  type="button"
                  onClick={() => {
                    setPreviewCitationSet({
                      citations: previewCitationSet?.citations ?? [
                        activePreviewCitation,
                      ],
                      initialIndex: index,
                    });
                  }}
                  className="app-focus hover:bg-app-subtle w-full rounded-lg p-2 text-start"
                >
                  <span className="text-app-ink-muted flex gap-x-3 text-xs">
                    <span>{citationOrdinal(index)}</span>
                    {citation.page_number ? (
                      <span>
                        {tc("citationPositionPage", {
                          page: citation.page_number,
                        })}
                      </span>
                    ) : null}
                  </span>
                  <span
                    dir="auto"
                    className="text-app-ink block truncate text-start text-sm"
                  >
                    {citationDisplayTitle(citation, tc("unknownDocument"))}
                  </span>
                  {citation.text_snippet ? (
                    <span
                      dir="auto"
                      className="text-app-ink-muted mt-0.5 line-clamp-2 text-start text-xs"
                    >
                      {citation.text_snippet}
                    </span>
                  ) : null}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-app-ink-muted text-sm">
            {tc("citationRelatedEmpty")}
          </p>
        )}
      </section>
    </div>
  );
}
