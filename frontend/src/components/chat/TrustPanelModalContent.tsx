import { lazy, Suspense } from "react";

import { BookmarkPlus, X } from "lucide-react";
import { useTranslations } from "next-intl";

import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { IconButton } from "@/components/ui/IconButton";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatFeedbackController } from "@/components/chat/hooks/useChatFeedback";
import type { ChatOverlaysController } from "@/components/chat/hooks/useChatOverlays";
import type { ChatSessionController } from "@/components/chat/hooks/useChatSession";
import type { CitationPanelController } from "@/components/chat/hooks/useCitationPanel";
import type { ChatCitationResponse } from "@/lib/api/chat";

const AnswerTrustPanel = lazy(() =>
  import("@/components/chat/AnswerTrustPanel").then((module) => ({
    default: module.AnswerTrustPanel,
  })),
);

/** "Explain answer" drawer that hosts the trust panel. */
export function TrustPanelModalContent({
  openTrustPanelTurn,
  showDebugDetails,
  session,
  panel,
  feedback,
  overlays,
}: {
  openTrustPanelTurn: ChatTurn;
  showDebugDetails: boolean;
  session: ChatSessionController;
  panel: CitationPanelController;
  feedback: ChatFeedbackController;
  overlays: ChatOverlaysController;
}) {
  const tc = useTranslations("chat.page");
  const { setSelectedResponseMessageId } = session;
  const { setIsKnowledgeHubOpen, setPreviewCitationSet } = panel;
  const {
    chatFeedbackEnabled,
    setTrustPanelFeedbackMessageId,
    setTrustPanelFeedbackContext,
  } = feedback;
  const {
    trustPanelOverlayRef,
    trustPanelModalRef,
    setOpenTrustPanelMessageId,
    setSaveKnowledgeCardMessageId,
  } = overlays;

  return (
    <div
      ref={trustPanelOverlayRef}
      className="bg-app-overlay fixed inset-0 z-50 flex justify-end"
      onClick={(event) => {
        if (event.target === trustPanelOverlayRef.current) {
          setOpenTrustPanelMessageId(null);
        }
      }}
    >
      <div
        ref={trustPanelModalRef}
        role="dialog"
        aria-modal="true"
        aria-label={tc("answerExplanation")}
        className="app-drawer-in bg-app-surface text-app-ink flex h-full w-full flex-col shadow-xl sm:max-w-[720px]"
      >
        <div className="border-app-border flex h-14 shrink-0 items-center justify-between gap-4 border-b px-4 sm:px-6">
          <h2 className="truncate text-base font-semibold">
            {tc("answerExplanation")}
          </h2>
          <div className="flex shrink-0 items-center gap-1">
            <Button
              variant="ghost"
              size="sm"
              data-testid="trust-panel-save-knowledge-card-btn"
              aria-label={tc("saveKnowledgeCard")}
              icon={<BookmarkPlus aria-hidden="true" className="h-4 w-4" />}
              onClick={() =>
                setSaveKnowledgeCardMessageId(
                  openTrustPanelTurn.response.message_id,
                )
              }
            >
              <span className="hidden sm:inline">
                {tc("saveKnowledgeCard")}
              </span>
            </Button>
            <IconButton
              data-overlay-autofocus="true"
              label={tc("closeAnswerExplanation")}
              icon={<X aria-hidden="true" className="h-4 w-4" />}
              onClick={() => setOpenTrustPanelMessageId(null)}
            />
          </div>
        </div>
        <div className="rudix-chat-scrollbar min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
          <Suspense fallback={<LoadingState compact />}>
            <AnswerTrustPanel
              messageId={openTrustPanelTurn.response.message_id}
              confidenceScore={openTrustPanelTurn.response.confidence_score}
              confidenceCategory={
                openTrustPanelTurn.response.confidence_category
              }
              confidenceExplanation={
                openTrustPanelTurn.response.confidence_explanation
              }
              citationValidationFailed={
                openTrustPanelTurn.response.citation_validation_failed
              }
              verificationFailed={
                openTrustPanelTurn.response.verification_failed
              }
              sourceFreshnessWarning={
                openTrustPanelTurn.response.source_freshness_warning
              }
              sourceFreshnessWarningReason={
                openTrustPanelTurn.response.source_freshness_warning_reason
              }
              sourceFreshnessWarningCode={
                openTrustPanelTurn.response.source_freshness_warning_code
              }
              policyApplied={openTrustPanelTurn.response.policy_applied}
              policyOutcome={openTrustPanelTurn.response.policy_outcome}
              policyViolatedRules={
                openTrustPanelTurn.response.policy_violated_rules
              }
              policyWarningFlags={
                openTrustPanelTurn.response.policy_warning_flags
              }
              policyDisclaimer={openTrustPanelTurn.response.policy_disclaimer}
              citations={openTrustPanelTurn.response.citations}
              debug={openTrustPanelTurn.response.debug}
              trustMetadata={openTrustPanelTurn.response.trust_metadata}
              showInterpretationDetails={showDebugDetails}
              hideHeader
              onOpenCitation={(citation) => {
                const { citations } = openTrustPanelTurn.response;
                // The panel lists copies from the trust metadata, not the same objects.
                const index = citations.findIndex(
                  (item) =>
                    item.document_id === citation.document_id &&
                    item.chunk_id === citation.chunk_id,
                );
                setSelectedResponseMessageId(
                  openTrustPanelTurn.response.message_id,
                );
                setOpenTrustPanelMessageId(null);
                setIsKnowledgeHubOpen(false);
                setPreviewCitationSet({
                  citations:
                    index >= 0 ? citations : [citation as ChatCitationResponse],
                  initialIndex: Math.max(0, index),
                });
              }}
              onReportIssue={
                chatFeedbackEnabled
                  ? (context) => {
                      setTrustPanelFeedbackMessageId(
                        openTrustPanelTurn.response.message_id,
                      );
                      setTrustPanelFeedbackContext(context);
                    }
                  : undefined
              }
              onSaveAsKnowledgeCard={() =>
                setSaveKnowledgeCardMessageId(
                  openTrustPanelTurn.response.message_id,
                )
              }
            />
          </Suspense>
        </div>
      </div>
    </div>
  );
}
