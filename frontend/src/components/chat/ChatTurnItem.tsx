import { memo, useCallback, useMemo, useRef } from "react";

import { useTranslations } from "next-intl";

import { AnswerNotices } from "@/components/chat/AnswerNotices";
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
import { NotFoundAnswer } from "@/components/chat/NotFoundAnswer";
import { RelatedFilesNote } from "@/components/chat/RelatedFilesNote";
import { citationDisplayTitle } from "@/components/chat/chat-citations";
import { agentErrorText } from "@/components/chat/agent-error-text";
import { answerWithSourceMarkers } from "@/components/chat/chat-sentence-links";
import { agentRunStatusClass } from "@/components/chat/chat-session-utils";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";
import { useCitationLinks } from "@/components/chat/hooks/useCitationLinks";
import { AnswerText } from "@/components/chat/rich-answer/AnswerText";
import { SuggestedKnowledgeCard } from "@/components/verified-answers/SuggestedKnowledgeCard";

export type ChatTurnItemProps = ChatTurnView & {
  turn: ChatTurn;
  /** First selected collection, for knowledge-card suggestions. */
  collectionId: string | null;
  /** Stable for the life of the thread (useChatTurnHandlers). */
  handlers: ChatTurnHandlers;
  /** Number of the source of this answer that is open in the side panel. */
  openCitationNumber?: number | null;
  /** Position in the thread; set as data-index for the virtualiser. */
  index?: number;
  /** Virtualiser measuring ref (stable), so rows can have dynamic heights. */
  measureRef?: (element: Element | null) => void;
};

/**
 * One completed question/answer turn. Memoised (R05-11): every prop is a
 * primitive, the immutable turn object, or the stable handlers object, so a
 * streaming token or an unrelated page update never re-renders it.
 */
export const ChatTurnItem = memo(function ChatTurnItem({
  turn,
  collectionId,
  handlers,
  openCitationNumber = null,
  index,
  measureRef,
  ...view
}: ChatTurnItemProps) {
  const tc = useTranslations("chat.page");
  const tt = useTranslations("chat.trustPanel");
  const { response } = turn;
  const articleRef = useRef<HTMLElement>(null);
  const linkProps = useCitationLinks(
    articleRef,
    response.citations,
    openCitationNumber,
  );
  // Answers from before the sentence sources: matched by the verified claims.
  const answer = useMemo(
    () =>
      response.sentence_sources
        ? response.answer
        : answerWithSourceMarkers(response),
    [response],
  );
  // A failed run has no answer but its error, which is said below.
  const onlyError = response.agent_run_error?.message === response.answer;
  const isGuidance =
    response.trust_metadata?.query_interpretation?.answer_mode === "guidance";
  const openCitation = useCallback(
    (citationIndex: number) =>
      openCitationPreview(turn, handlers, citationIndex),
    [turn, handlers],
  );
  const renderCitation = useCallback(
    (citationIndex: number) => (
      <CitationMarkerChip
        number={citationIndex + 1}
        title={citationDisplayTitle(
          turn.response.citations[citationIndex],
          tc("documentFallback"),
        )}
        quote={turn.response.citations[citationIndex].text_snippet}
        onOpen={() => openCitation(citationIndex)}
      />
    ),
    [turn, openCitation, tc],
  );

  return (
    <li
      ref={measureRef}
      data-index={index}
      data-chat-turn={response.message_id}
      className="space-y-6"
    >
      <ChatQuestion text={turn.question} />

      <article
        ref={articleRef}
        aria-label={tc("assistantName")}
        className="min-w-0"
        {...linkProps}
      >
        {isGuidance || response.scope_label || response.agent_run_status ? (
          <p className="text-app-ink-muted mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            {isGuidance ? <span>{tt("badge.guidance")}</span> : null}
            {response.scope_label ? (
              <span className="first-letter:uppercase">
                {response.scope_label}
              </span>
            ) : null}
            {response.agent_run_status ? (
              <>
                <span
                  className={agentRunStatusClass(response.agent_run_status)}
                >
                  {tc("agentStatus", { status: response.agent_run_status })}
                </span>
                <button
                  type="button"
                  onClick={() => handlers.openKnowledgeHub(response.message_id)}
                  className="app-focus text-app-accent rounded hover:underline"
                >
                  {tc("agentSteps")}
                </button>
              </>
            ) : null}
          </p>
        ) : null}

        <AnswerNotices response={response} onOpenCitation={openCitation} />

        {onlyError ? null : response.not_found ? (
          <NotFoundAnswer
            onEditQuestion={() => handlers.editQuestion(turn.question)}
          />
        ) : (
          <>
            {view.isLatestTurn ? (
              <SuggestedKnowledgeCard
                query={turn.question}
                collectionId={collectionId}
              />
            ) : null}
            <AnswerText
              text={answer}
              className="text-app-ink text-base leading-relaxed break-words"
              citationCount={response.citations.length}
              sources={response.sentence_sources}
              renderCitation={renderCitation}
            />
            <ChatCitationChips turn={turn} handlers={handlers} />
            <RelatedFilesNote
              related={response.trust_metadata?.related_sources}
            />
          </>
        )}
        {response.agent_run_error ? (
          <p className="text-app-danger mt-3 text-sm">
            {tc("agentStopReason", {
              reason: agentErrorText(response.agent_run_error, tc),
            })}
          </p>
        ) : null}
        <ChatTurnActions turn={turn} view={view} handlers={handlers} />
      </article>
    </li>
  );
});
