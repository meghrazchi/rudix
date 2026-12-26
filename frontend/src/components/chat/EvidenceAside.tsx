import { X } from "lucide-react";
import { useTranslations } from "next-intl";

import { CitationDetails } from "@/components/chat/CitationDetails";
import { KnowledgeHub } from "@/components/chat/KnowledgeHub";
import { toAbsoluteBrowserHref } from "@/components/chat/chat-citations";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { AgentRunTimelineController } from "@/components/chat/hooks/useAgentRunTimeline";
import type { CitationPanelController } from "@/components/chat/hooks/useCitationPanel";
import { Button, buttonClass } from "@/components/ui/Button";
import { IconButton } from "@/components/ui/IconButton";
import { getApiErrorMessage } from "@/lib/api/errors";
import { copyToClipboard } from "@/lib/export-utils";

/** Right-hand panel: citation details or the knowledge hub. */
export function EvidenceAside({
  panel,
  agentRun,
  selectedCitationTurn,
  canDecideApprovals,
  showDebugDetails,
}: {
  panel: CitationPanelController;
  agentRun: AgentRunTimelineController;
  selectedCitationTurn: ChatTurn | null;
  canDecideApprovals: boolean;
  showDebugDetails: boolean;
}) {
  const tc = useTranslations("chat.page");
  const {
    isKnowledgeHubOpen,
    previewCitationSet,
    setIsKnowledgeHubOpen,
    setPreviewCitationSet,
    copiedCitationLinkKey,
    setCopiedCitationLinkKey,
    citationDownloadMutation,
    selectedCitationDocumentCount,
    activePreviewCitation,
    activePreviewCitationSourceHref,
    isActivePreviewCitationSourceExternal,
    activePreviewCitationKey,
  } = panel;

  const isOpen = isKnowledgeHubOpen || previewCitationSet !== null;
  const confidence = selectedCitationTurn
    ? {
        high: tc("confidenceHigh"),
        medium: tc("confidenceMedium"),
        low: tc("confidenceLow"),
      }[selectedCitationTurn.response.confidence_category]
    : null;

  function copyLink() {
    if (!activePreviewCitationSourceHref || !activePreviewCitationKey) return;
    void copyToClipboard(
      toAbsoluteBrowserHref(activePreviewCitationSourceHref),
    ).then(() => {
      setCopiedCitationLinkKey(activePreviewCitationKey);
      window.setTimeout(() => setCopiedCitationLinkKey(null), 1800);
    });
  }

  return (
    <aside
      aria-label={
        activePreviewCitation
          ? tc("citationDetailsTitle")
          : tc("knowledgeHubTitle")
      }
      className={
        isOpen
          ? "border-app-border bg-app-surface fixed inset-0 z-40 flex min-h-0 flex-col overflow-hidden border-s sm:start-auto sm:w-[420px] xl:static xl:z-auto xl:w-auto"
          : "hidden"
      }
    >
      <div className="flex h-14 shrink-0 items-center justify-between gap-3 px-4">
        <h2 className="text-app-ink text-base font-semibold">
          {activePreviewCitation
            ? tc("citationDetailsTitle")
            : tc("knowledgeHubTitle")}
        </h2>
        <IconButton
          label={
            activePreviewCitation
              ? tc("closeCitationDetails")
              : tc("closeKnowledgeHub")
          }
          icon={<X aria-hidden="true" className="h-4 w-4" />}
          onClick={() => {
            setIsKnowledgeHubOpen(false);
            setPreviewCitationSet(null);
          }}
        />
      </div>

      <div className="rudix-chat-scrollbar flex-1 overflow-y-auto px-4 pb-6">
        {activePreviewCitation ? (
          <CitationDetails
            panel={panel}
            activePreviewCitation={activePreviewCitation}
          />
        ) : (
          <>
            {confidence ? (
              <p className="text-app-ink-muted mb-4 flex flex-wrap gap-x-4 text-sm">
                <span>
                  {tc("confidenceMetric")}:{" "}
                  <span className="text-app-ink">{confidence}</span>
                </span>
                <span>
                  {tc("sourcesMetric")}:{" "}
                  <span className="text-app-ink">
                    {selectedCitationDocumentCount}
                  </span>
                </span>
              </p>
            ) : null}
            <KnowledgeHub
              panel={panel}
              agentRun={agentRun}
              selectedCitationTurn={selectedCitationTurn}
              canDecideApprovals={canDecideApprovals}
              showDebugDetails={showDebugDetails}
            />
          </>
        )}
      </div>

      {activePreviewCitation ? (
        <div className="border-app-border space-y-2 border-t p-4">
          {citationDownloadMutation.isError ? (
            <p role="alert" className="text-app-danger text-sm">
              {getApiErrorMessage(citationDownloadMutation.error)}
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            {isActivePreviewCitationSourceExternal ? (
              <a
                href={activePreviewCitationSourceHref ?? "#"}
                target="_blank"
                rel="noopener noreferrer"
                className={buttonClass("primary", "sm")}
              >
                {tc("citationOpenSource")}
              </a>
            ) : (
              <Button
                variant="primary"
                size="sm"
                href={activePreviewCitationSourceHref ?? "#"}
              >
                {tc("citationOpenSource")}
              </Button>
            )}
            <Button size="sm" onClick={copyLink}>
              {copiedCitationLinkKey === activePreviewCitationKey
                ? tc("citationCopiedLink")
                : tc("citationCopyLink")}
            </Button>
            <Button
              size="sm"
              disabled={citationDownloadMutation.isPending}
              onClick={() =>
                citationDownloadMutation.mutate(activePreviewCitation)
              }
            >
              {citationDownloadMutation.isPending
                ? tc("citationDownloading")
                : tc("citationDownload")}
            </Button>
          </div>
          <Button
            variant="ghost"
            size="sm"
            className="-ms-3"
            onClick={() => {
              setPreviewCitationSet(null);
              setIsKnowledgeHubOpen(true);
            }}
          >
            {tc("citationReadCollectionInsights")}
          </Button>
        </div>
      ) : null}
    </aside>
  );
}
