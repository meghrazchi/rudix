import { useEffect, useRef } from "react";

import dynamic from "next/dynamic";
import { ArrowLeft, ChevronLeft, ChevronRight } from "lucide-react";
import { useTranslations } from "next-intl";

import { CitationDetails } from "@/components/chat/CitationDetails";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { AgentRunTimelineController } from "@/components/chat/hooks/useAgentRunTimeline";
import type { CitationPanelController } from "@/components/chat/hooks/useCitationPanel";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { Button } from "@/components/ui/Button";
import { IconButton } from "@/components/ui/IconButton";

const KnowledgeHub = dynamic(
  () =>
    import("@/components/chat/KnowledgeHub").then(
      (module) => module.KnowledgeHub,
    ),
  { ssr: false, loading: () => <SkeletonBlock rows={4} /> },
);

type EvidenceAsideProps = {
  panel: CitationPanelController;
  agentRun: AgentRunTimelineController;
  selectedCitationTurn: ChatTurn | null;
  canDecideApprovals: boolean;
  showDebugDetails: boolean;
};

/** Panel beside the answer: one opened source, or all details of the answer. */
export function EvidenceAside(props: EvidenceAsideProps) {
  const { isKnowledgeHubOpen, previewCitationSet } = props.panel;
  if (!isKnowledgeHubOpen && previewCitationSet === null) return null;
  return <OpenPanel {...props} />;
}

function OpenPanel({
  panel,
  agentRun,
  selectedCitationTurn,
  canDecideApprovals,
  showDebugDetails,
}: EvidenceAsideProps) {
  const tc = useTranslations("chat.page");
  const {
    setIsKnowledgeHubOpen,
    previewCitationSet,
    previewCitationIndex,
    setPreviewCitationSet,
    showPreviewCitation,
    activePreviewCitation,
    activePreviewCitationKey,
  } = panel;
  const asideRef = useRef<HTMLElement>(null);
  const openerRef = useRef<Element | null>(null);

  // A source opened from the answer takes the focus to its name; "next" and
  // "previous" keep it on their button.
  useEffect(() => {
    const aside = asideRef.current;
    if (!aside || aside.contains(document.activeElement)) return;
    // The body has the focus when the clicked button was replaced by a new view.
    if (document.activeElement !== document.body) {
      openerRef.current = document.activeElement;
    }
    aside
      .querySelector<HTMLElement>("[data-panel-title]")
      ?.focus({ preventScroll: true });
  }, [activePreviewCitationKey]);

  function close() {
    const opener = openerRef.current;
    setIsKnowledgeHubOpen(false);
    setPreviewCitationSet(null);
    if (opener instanceof HTMLElement && opener.isConnected) {
      opener.focus({ preventScroll: true });
    }
  }

  const count = previewCitationSet?.citations.length ?? 0;

  return (
    <aside
      ref={asideRef}
      // Focusable by a click on its text, so that Escape works there too.
      tabIndex={-1}
      aria-label={
        activePreviewCitation
          ? tc("citationDetailsTitle")
          : tc("knowledgeHubTitle")
      }
      onKeyDown={(event) => {
        if (event.key === "Escape") close();
      }}
      className="border-app-border bg-app-surface fixed inset-0 z-40 flex min-h-0 flex-col overflow-hidden border-s outline-none sm:start-auto sm:w-[420px] xl:static xl:z-auto xl:w-auto"
    >
      <div className="flex h-14 shrink-0 items-center justify-between gap-2 px-2">
        <Button
          variant="ghost"
          size="sm"
          icon={
            <ArrowLeft aria-hidden="true" className="h-4 w-4 rtl:rotate-180" />
          }
          onClick={close}
        >
          {tc("backToAnswer")}
        </Button>
        {count > 1 ? (
          <div className="flex shrink-0 items-center">
            <IconButton
              label={tc("sourcePrevious")}
              icon={
                <ChevronLeft
                  aria-hidden="true"
                  className="h-4 w-4 rtl:rotate-180"
                />
              }
              aria-disabled={previewCitationIndex === 0}
              className="aria-disabled:opacity-40"
              onClick={() =>
                showPreviewCitation(Math.max(0, previewCitationIndex - 1))
              }
            />
            <span
              aria-live="polite"
              className="text-app-ink-muted text-sm tabular-nums"
            >
              {tc("sourceOf", { number: previewCitationIndex + 1, count })}
            </span>
            <IconButton
              label={tc("sourceNext")}
              icon={
                <ChevronRight
                  aria-hidden="true"
                  className="h-4 w-4 rtl:rotate-180"
                />
              }
              aria-disabled={previewCitationIndex === count - 1}
              className="aria-disabled:opacity-40"
              onClick={() =>
                showPreviewCitation(
                  Math.min(count - 1, previewCitationIndex + 1),
                )
              }
            />
          </div>
        ) : null}
      </div>

      {activePreviewCitation ? (
        <CitationDetails
          key={activePreviewCitationKey}
          panel={panel}
          citation={activePreviewCitation}
          onOpenDetails={
            showDebugDetails
              ? () => {
                  setPreviewCitationSet(null);
                  setIsKnowledgeHubOpen(true);
                }
              : undefined
          }
        />
      ) : (
        <div className="rudix-chat-scrollbar flex-1 overflow-y-auto px-4 pb-6">
          <h2
            data-panel-title
            tabIndex={-1}
            className="text-app-ink mb-4 text-base font-semibold outline-none"
          >
            {tc("knowledgeHubTitle")}
          </h2>
          <KnowledgeHub
            panel={panel}
            agentRun={agentRun}
            selectedCitationTurn={selectedCitationTurn}
            canDecideApprovals={canDecideApprovals}
            showDebugDetails={showDebugDetails}
          />
        </div>
      )}
    </aside>
  );
}
