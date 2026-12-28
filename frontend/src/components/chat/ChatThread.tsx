import { useCallback, useRef, useState } from "react";

import { useTranslations } from "next-intl";

import { ChatTurnItem } from "@/components/chat/ChatTurnItem";
import { ChatTurnRows } from "@/components/chat/ChatTurnRows";
import { StreamingMessage } from "@/components/chat/StreamingMessage";
import { isNewChatView } from "@/components/chat/chat-session-utils";
import { CHAT_VIRTUALIZE_MIN_TURNS } from "@/components/chat/chat-types";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import type { ChatFeedbackController } from "@/components/chat/hooks/useChatFeedback";
import type { ChatOverlaysController } from "@/components/chat/hooks/useChatOverlays";
import type { ChatSessionController } from "@/components/chat/hooks/useChatSession";
import type { ChatSubmitController } from "@/components/chat/hooks/useChatSubmit";
import { useChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";
import { useThreadScroll } from "@/components/chat/hooks/useThreadScroll";
import type { CitationPanelController } from "@/components/chat/hooks/useCitationPanel";
import { getApiErrorMessage } from "@/lib/api/errors";

const COLUMN = "mx-auto w-full max-w-[720px]";

/** The number or source row the reader used to open a source. */
function openedLink(messageId: string, citationNumber: number): Element | null {
  const turn = Array.from(
    document.querySelectorAll<HTMLElement>("[data-chat-turn]"),
  ).find((element) => element.dataset.chatTurn === messageId);
  const link = `[data-citation-number="${citationNumber}"]`;
  return (
    turn?.querySelector(`${link}:hover, ${link}:focus`) ??
    turn?.querySelector(link) ??
    null
  );
}

/**
 * The message list. Completed turns are memoised and, above
 * NEXT_PUBLIC_CHAT_VIRTUALIZE_MIN_TURNS, virtualised; the streaming turn is
 * the only part that renders per token (R05-11). The view follows new content
 * only while the user is at the bottom, and older history loads at the top
 * with the scroll position kept.
 */
export function ChatThread({
  session,
  panel,
  feedback,
  overlays,
  submit,
  selectedCollectionIds,
  onEditQuestion,
  virtualizeMinTurns = CHAT_VIRTUALIZE_MIN_TURNS,
}: {
  session: Pick<
    ChatSessionController,
    | "activeSessionId"
    | "activeSession"
    | "thread"
    | "pendingQuestion"
    | "sessionMessagesQuery"
    | "selectedResponseMessageId"
    | "setSelectedResponseMessageId"
    | "hasOlderMessages"
    | "isLoadingOlder"
    | "olderMessagesError"
    | "loadOlderMessages"
  >;
  panel: Pick<
    CitationPanelController,
    | "isKnowledgeHubOpen"
    | "previewCitationSet"
    | "setIsKnowledgeHubOpen"
    | "setPreviewCitationSet"
  >;
  feedback: Pick<
    ChatFeedbackController,
    | "chatFeedbackEnabled"
    | "feedbackByMessageId"
    | "feedbackDeleteMutation"
    | "feedbackSubmitMutation"
    | "setFeedbackModalMessageId"
  >;
  overlays: Pick<
    ChatOverlaysController,
    | "openTrustPanelMessageId"
    | "setOpenTrustPanelMessageId"
    | "copiedMessageId"
    | "setCopiedMessageId"
    | "setAnswerShareMessageId"
  >;
  submit: Pick<
    ChatSubmitController,
    "stream" | "regenerateDisabled" | "submitQuestionText" | "lastAsked"
  >;
  selectedCollectionIds: string[];
  /** Puts a question back into the composer, to change its words. */
  onEditQuestion: (question: string) => void;
  /** Threads with more turns than this are virtualised. */
  virtualizeMinTurns?: number;
}) {
  const tc = useTranslations("chat.page");
  const {
    activeSessionId,
    activeSession,
    thread,
    pendingQuestion,
    sessionMessagesQuery,
    hasOlderMessages,
    isLoadingOlder,
    olderMessagesError,
    loadOlderMessages,
  } = session;
  const { stream, regenerateDisabled, submitQuestionText } = submit;
  const containerRef = useRef<HTMLDivElement>(null);
  // The virtualiser needs the element in state: the container's ref is set
  // after the rows' layout effects run on the first commit.
  const [scrollElement, setScrollElement] = useState<HTMLDivElement | null>(
    null,
  );
  const attachContainer = useCallback((element: HTMLDivElement | null) => {
    containerRef.current = element;
    setScrollElement(element);
  }, []);
  const virtualize = thread.length > virtualizeMinTurns;

  const scroll = useThreadScroll({
    containerRef,
    activeSessionId,
    turnCount: thread.length,
    firstTurnId: thread[0]?.response.message_id ?? null,
    pendingQuestion,
    canLoadOlder: hasOlderMessages && !isLoadingOlder,
    loadOlder: loadOlderMessages,
    isPanelOpen: panel.isKnowledgeHubOpen || panel.previewCitationSet !== null,
  });

  const handlers = useChatTurnHandlers({
    session,
    panel,
    feedback,
    overlays,
    regenerate: (question) => {
      void submitQuestionText(question, false);
    },
    editQuestion: onEditQuestion,
    beforePreview: (messageId, citationNumber) =>
      scroll.holdInPlace(openedLink(messageId, citationNumber)),
  });

  const { followIfAtBottom } = scroll;
  const onContentGrow = useCallback(
    () => followIfAtBottom(),
    [followIfAtBottom],
  );

  const collectionId = selectedCollectionIds[0] ?? null;
  const openNumber = panel.previewCitationSet
    ? panel.previewCitationSet.initialIndex + 1
    : null;
  const renderTurn = (
    index: number,
    measureRef?: (el: Element | null) => void,
  ) => {
    const turn = thread[index];
    const messageId = turn.response.message_id;
    const isLatestTurn = index === thread.length - 1;
    const rating = feedback.feedbackByMessageId[messageId]?.rating;
    return (
      <ChatTurnItem
        key={messageId}
        turn={turn}
        index={index}
        measureRef={measureRef}
        collectionId={collectionId}
        handlers={handlers}
        openCitationNumber={
          messageId === session.selectedResponseMessageId ? openNumber : null
        }
        isLatestTurn={isLatestTurn}
        regenerateDisabled={isLatestTurn && regenerateDisabled}
        isTrustPanelOpen={overlays.openTrustPanelMessageId === messageId}
        isCopied={overlays.copiedMessageId === messageId}
        feedbackEnabled={feedback.chatFeedbackEnabled}
        feedbackRating={rating === "up" || rating === "down" ? rating : null}
      />
    );
  };

  const latestTurn = thread.at(-1);
  const isAnswered =
    !pendingQuestion &&
    latestTurn !== undefined &&
    latestTurn.question === submit.lastAsked;

  const isNewChat = isNewChatView(session);
  const historyExpected =
    Boolean(activeSession && activeSession.message_count > 0) &&
    thread.length === 0;

  return (
    <div
      ref={attachContainer}
      onScroll={scroll.onScroll}
      data-testid="chat-thread"
      className={
        isNewChat
          ? "shrink-0 px-4 pb-6"
          : "rudix-chat-scrollbar min-h-0 flex-1 overflow-y-auto px-4 pt-4 pb-8 lg:px-6"
      }
    >
      {/* Focus stays in the composer, so the end of the wait is announced. */}
      <p role="status" className="sr-only">
        {isAnswered
          ? tc("answerReady", { count: latestTurn.response.citations.length })
          : null}
      </p>
      {isNewChat ? (
        <h2 className="text-app-ink text-center text-2xl font-semibold text-balance sm:text-[28px]">
          {tc("noMessages")}
        </h2>
      ) : null}

      {historyExpected && sessionMessagesQuery.isLoading ? (
        <LoadingState compact title={tc("loadingHistory")} />
      ) : null}

      {historyExpected && sessionMessagesQuery.isError ? (
        <div className={COLUMN}>
          <ErrorState
            compact
            title={tc("loadHistoryError")}
            error={sessionMessagesQuery.error}
            description={getApiErrorMessage(sessionMessagesQuery.error)}
            onRetry={() => {
              void sessionMessagesQuery.refetch();
            }}
          />
        </div>
      ) : null}

      {hasOlderMessages || isLoadingOlder || olderMessagesError ? (
        <div className="mb-6 flex justify-center">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void scroll.loadOlderAnchored()}
            disabled={isLoadingOlder || !hasOlderMessages}
            aria-busy={isLoadingOlder}
          >
            {isLoadingOlder
              ? tc("loadingOlderMessages")
              : olderMessagesError
                ? tc("loadOlderMessagesRetry")
                : tc("loadOlderMessages")}
          </Button>
        </div>
      ) : null}

      {thread.length > 0 || pendingQuestion ? (
        <>
          {virtualize ? (
            <ChatTurnRows
              count={thread.length}
              scrollElement={scrollElement}
              getItemKey={(index) => thread[index].response.message_id}
              renderTurn={renderTurn}
              registerScrollToEnd={scroll.registerScrollToEnd}
            />
          ) : null}
          <ul
            className={`${COLUMN} space-y-12 ${virtualize && pendingQuestion ? "mt-12" : ""}`}
          >
            {virtualize ? null : thread.map((_, index) => renderTurn(index))}
            {pendingQuestion ? (
              <StreamingMessage
                pendingQuestion={pendingQuestion}
                stream={stream}
                onContentGrow={onContentGrow}
              />
            ) : null}
          </ul>
        </>
      ) : null}
    </div>
  );
}
