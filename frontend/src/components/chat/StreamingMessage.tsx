import { useEffect, useLayoutEffect, useSyncExternalStore } from "react";

import { useTranslations } from "next-intl";

import { ActivityTimeline } from "@/components/chat/ActivityTimeline";
import { ChatQuestion } from "@/components/chat/ChatQuestion";
import { ChatResponseLoadingState } from "@/components/chat/ChatResponseLoadingState";
import {
  CHAT_WEBSOCKET_ENABLED,
  STREAMING_PLACEHOLDER_ENABLED,
} from "@/components/chat/chat-types";
import type { ChatStreamController } from "@/components/chat/hooks/useChatStream";
import {
  AnswerText,
  preloadRichAnswer,
} from "@/components/chat/rich-answer/AnswerText";

/**
 * The in-progress assistant turn: pending question, timeline, partial text.
 *
 * The only subscriber of the streamed-text store (R05-11): a token re-renders
 * this component and nothing else. Text before `generation.final` is
 * provisional and is shown without citation markers; the finished turn
 * (interactive citations) replaces it on `chat.completed`.
 */
export function StreamingMessage({
  pendingQuestion,
  stream,
  onContentGrow,
}: {
  pendingQuestion: string;
  stream: Pick<
    ChatStreamController,
    "timelineSteps" | "phaseLabel" | "textStore"
  >;
  /** Called after streamed text changed, e.g. to keep the thread at the bottom. */
  onContentGrow?: () => void;
}) {
  const tc = useTranslations("chat.page");
  const { timelineSteps, phaseLabel, textStore } = stream;
  const snapshot = useSyncExternalStore(
    textStore.subscribe,
    textStore.getSnapshot,
    textStore.getServerSnapshot,
  );
  const partialAnswer = snapshot.text;
  const provisional = !snapshot.final;

  useLayoutEffect(() => {
    if (snapshot.version > 0) onContentGrow?.();
  }, [snapshot.version, onContentGrow]);

  // Fetch the rich renderer while retrieval runs, before the first token.
  useEffect(() => {
    preloadRichAnswer();
  }, []);

  return (
    <li className="space-y-6">
      <ChatQuestion text={pendingQuestion} />
      {CHAT_WEBSOCKET_ENABLED && timelineSteps.length > 0 && (
        <ActivityTimeline steps={timelineSteps} />
      )}
      {CHAT_WEBSOCKET_ENABLED && partialAnswer ? (
        <article aria-label={tc("assistantName")} className="min-w-0">
          <AnswerText
            text={partialAnswer}
            streaming={provisional}
            className="text-app-ink text-base leading-relaxed break-words"
            containerProps={{
              "data-testid": "streaming-answer",
              "data-stream-state": provisional ? "provisional" : "final",
              "aria-busy": provisional,
            }}
            trailing={
              provisional ? (
                <span
                  className="bg-app-accent ms-0.5 inline-block h-4 w-0.5 animate-pulse align-middle"
                  aria-hidden="true"
                />
              ) : null
            }
          />
        </article>
      ) : (
        <ChatResponseLoadingState
          label={
            CHAT_WEBSOCKET_ENABLED && phaseLabel
              ? phaseLabel
              : STREAMING_PLACEHOLDER_ENABLED
                ? tc("streamingLabel")
                : tc("generatingLabel")
          }
        />
      )}
    </li>
  );
}
