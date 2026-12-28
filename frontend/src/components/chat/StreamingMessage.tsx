import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useState,
  useSyncExternalStore,
} from "react";

import { useTranslations } from "next-intl";

import { CitationMarkerChip } from "@/components/chat/ChatCitationChips";
import { ChatQuestion } from "@/components/chat/ChatQuestion";
import {
  ChatResponseLoadingState,
  StatusLine,
} from "@/components/chat/ChatResponseLoadingState";
import { citationDisplayTitle } from "@/components/chat/chat-citations";
import { CHAT_WEBSOCKET_ENABLED } from "@/components/chat/chat-types";
import type { ChatStreamController } from "@/components/chat/hooks/useChatStream";
import {
  AnswerText,
  preloadRichAnswer,
} from "@/components/chat/rich-answer/AnswerText";

/** After this long without a word, the reader is told that it still works. */
const SLOW_AFTER_MS = 15_000;

/**
 * The in-progress assistant turn: pending question, what happens, partial text.
 *
 * The only subscriber of the streamed-text store (R05-11): a token re-renders
 * this component and nothing else. Text before `generation.final` is
 * provisional and is shown without citation numbers. The final text brings
 * them, in the same place as in the finished turn, which replaces this one on
 * `chat.completed` and makes them clickable.
 */
export function StreamingMessage({
  pendingQuestion,
  stream,
  onContentGrow,
}: {
  pendingQuestion: string;
  stream: Pick<
    ChatStreamController,
    "phaseLabel" | "isFinishing" | "textStore"
  >;
  /** Called after streamed text changed, e.g. to keep the thread at the bottom. */
  onContentGrow?: () => void;
}) {
  const tc = useTranslations("chat.page");
  const { phaseLabel, isFinishing, textStore } = stream;
  const snapshot = useSyncExternalStore(
    textStore.subscribe,
    textStore.getSnapshot,
    textStore.getServerSnapshot,
  );
  const [isSlow, setIsSlow] = useState(false);
  const partialAnswer = snapshot.text;
  const provisional = !snapshot.final;
  const { sources, citations } = snapshot;
  const renderCitation = useCallback(
    (index: number) => (
      <CitationMarkerChip
        number={index + 1}
        title={citationDisplayTitle(citations[index], tc("documentFallback"))}
      />
    ),
    [citations, tc],
  );

  useLayoutEffect(() => {
    if (snapshot.version > 0) onContentGrow?.();
  }, [snapshot.version, onContentGrow]);

  // Fetch the rich renderer while retrieval runs, before the first token.
  useEffect(() => {
    preloadRichAnswer();
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setIsSlow(true), SLOW_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, []);

  return (
    <li className="space-y-6">
      <ChatQuestion text={pendingQuestion} />
      {CHAT_WEBSOCKET_ENABLED && partialAnswer ? (
        <article aria-label={tc("assistantName")} className="min-w-0">
          <AnswerText
            text={partialAnswer}
            streaming={provisional}
            citationCount={sources ? citations.length : 0}
            sources={sources}
            renderCitation={renderCitation}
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
          {isFinishing ? (
            <StatusLine className="mt-3" label={phaseLabel} />
          ) : null}
        </article>
      ) : (
        <ChatResponseLoadingState
          label={phaseLabel ?? tc("generatingLabel")}
          note={isSlow ? tc("waitingSlow") : null}
        />
      )}
    </li>
  );
}
