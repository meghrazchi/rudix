import { memo, useCallback, type ReactNode } from "react";

import { TriangleAlert } from "lucide-react";
import { useTranslations } from "next-intl";

import {
  ChatCitationChips,
  CitationMarkerChip,
  openCitationPreview,
} from "@/components/chat/ChatCitationChips";
import { ChatQuestion } from "@/components/chat/ChatQuestion";
import {
  ChatTurnActions,
  type ChatTurnView,
} from "@/components/chat/ChatTurnActions";
import { ConflictWarningCard } from "@/components/chat/ConflictIndicators";
import { RelatedFilesNote } from "@/components/chat/RelatedFilesNote";
import { citationDisplayTitle } from "@/components/chat/chat-citations";
import { agentRunStatusClass } from "@/components/chat/chat-session-utils";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";
import { AnswerText } from "@/components/chat/rich-answer/AnswerText";
import { SuggestedKnowledgeCard } from "@/components/verified-answers/SuggestedKnowledgeCard";

export type ChatTurnItemProps = ChatTurnView & {
  turn: ChatTurn;
  /** First selected collection, for knowledge-card suggestions. */
  collectionId: string | null;
  /** Stable for the life of the thread (useChatTurnHandlers). */
  handlers: ChatTurnHandlers;
  /** Position in the thread; set as data-index for the virtualiser. */
  index?: number;
  /** Virtualiser measuring ref (stable), so rows can have dynamic heights. */
  measureRef?: (element: Element | null) => void;
};

function AnswerNotice({ children }: { children: ReactNode }) {
  return (
    <p className="text-app-ink mb-4 flex items-start gap-2 text-sm">
      <TriangleAlert
        aria-hidden="true"
        className="text-app-warning mt-0.5 h-4 w-4 shrink-0"
      />
      <span>{children}</span>
    </p>
  );
}

/**
 * One completed question/answer turn. Memoised (R05-11): every prop is a
 * primitive, the immutable turn object, or the stable handlers object, so a
 * streaming token or an unrelated page update never re-renders it.
 */
export const ChatTurnItem = memo(function ChatTurnItem({
  turn,
  collectionId,
  handlers,
  index,
  measureRef,
  ...view
}: ChatTurnItemProps) {
  const tc = useTranslations("chat.page");
  const tt = useTranslations("chat.trustPanel");
  const { response } = turn;
  const isGuidance =
    response.trust_metadata?.query_interpretation?.answer_mode === "guidance";
  const renderCitation = useCallback(
    (citationIndex: number) => (
      <CitationMarkerChip
        number={citationIndex + 1}
        title={citationDisplayTitle(
          turn.response.citations[citationIndex],
          tc("documentFallback"),
        )}
        onOpen={() => openCitationPreview(turn, handlers, citationIndex)}
      />
    ),
    [turn, handlers, tc],
  );

  return (
    <li
      ref={measureRef}
      data-index={index}
      data-chat-turn={response.message_id}
      className="space-y-6"
    >
      <ChatQuestion text={turn.question} />

      <article aria-label={tc("assistantName")} className="min-w-0">
        {isGuidance || response.scope_label || response.agent_run_status ? (
          <p className="text-app-ink-muted mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            {isGuidance ? <span>{tt("badge.guidance")}</span> : null}
            {response.scope_label ? (
              <span className="first-letter:uppercase">
                {response.scope_label}
              </span>
            ) : null}
            {response.agent_run_status ? (
              <span className={agentRunStatusClass(response.agent_run_status)}>
                {tc("agentStatus", { status: response.agent_run_status })}
              </span>
            ) : null}
          </p>
        ) : null}

        {response.citation_validation_failed && !response.not_found ? (
          <AnswerNotice>{tc("citationValidationFailed")}</AnswerNotice>
        ) : null}

        <ConflictWarningCard
          conflictDetected={response.conflict_detected}
          agreementLevel={response.agreement_level}
          conflictSummary={response.conflict_summary}
          preferredDocumentIds={response.preferred_document_ids}
        />

        {response.citations.some(
          (citation) =>
            citation.doc_stale_warning ||
            citation.doc_expired_warning ||
            citation.doc_is_excluded_status,
        ) ? (
          <AnswerNotice>{tc("staleCitationsNotice")}</AnswerNotice>
        ) : null}

        {response.not_found ? (
          <div>
            <p className="text-app-ink text-base leading-relaxed">
              {tc("notFoundAnswer")}
            </p>
            <p className="text-app-ink-muted mt-1 text-sm">
              {tc("notFoundHint")}
            </p>
          </div>
        ) : (
          <>
            <SuggestedKnowledgeCard
              query={turn.question}
              collectionId={collectionId}
            />
            <AnswerText
              text={response.answer}
              className="text-app-ink text-base leading-relaxed break-words"
              citationCount={response.citations.length}
              renderCitation={renderCitation}
            />
            <ChatCitationChips turn={turn} handlers={handlers} />
            {response.citations[0]?.text_snippet ? (
              <button
                type="button"
                title={tc("knowledgeHubTitle")}
                onClick={() => handlers.openKnowledgeHub(response.message_id)}
                className="app-focus border-app-border text-app-ink-muted hover:border-app-accent hover:text-app-ink mt-2 w-full border-s-2 ps-3 text-start text-sm"
              >
                <span dir="auto" className="line-clamp-2 text-start">
                  {response.citations[0].text_snippet}
                </span>
              </button>
            ) : null}
            <RelatedFilesNote
              related={response.trust_metadata?.related_sources}
            />
          </>
        )}
        {response.agent_run_error ? (
          <p className="text-app-danger mt-3 text-sm">
            {tc("agentStopReason", {
              reason: response.agent_run_error.message,
            })}
          </p>
        ) : null}
        <ChatTurnActions turn={turn} view={view} handlers={handlers} />
      </article>
    </li>
  );
});
