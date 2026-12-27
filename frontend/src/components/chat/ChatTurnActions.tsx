import type { ReactNode } from "react";
import {
  Check,
  Copy,
  Info,
  RotateCw,
  Share,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";
import { IconButton } from "@/components/ui/IconButton";

// On demand: the chat is close to the size limit of its page.
const RepeatQuestionButton = dynamic(
  () =>
    import("@/components/automations/chat/RepeatQuestionButton").then(
      (module) => module.RepeatQuestionButton,
    ),
  { ssr: false },
);

/** Per-turn view state, all primitives so `ChatTurnItem` memoises (R05-11). */
export type ChatTurnView = {
  isLatestTurn: boolean;
  /** Only meaningful on the latest turn; pass false elsewhere. */
  regenerateDisabled: boolean;
  isTrustPanelOpen: boolean;
  isCopied: boolean;
  feedbackEnabled: boolean;
  feedbackRating: "up" | "down" | null;
};

const ICON = "h-4 w-4";

export function ChatTurnActions({
  turn,
  view,
  handlers,
}: {
  turn: ChatTurn;
  view: ChatTurnView;
  handlers: ChatTurnHandlers;
}) {
  const tc = useTranslations("chat.page");
  const messageId = turn.response.message_id;
  const answered = !turn.response.not_found;

  const action = (
    label: string,
    icon: ReactNode,
    onClick: () => void,
    options: {
      title?: string;
      className?: string;
      disabled?: boolean;
      "aria-expanded"?: boolean;
      "aria-pressed"?: boolean;
    } = {},
  ) => (
    <IconButton
      size="sm"
      label={label}
      icon={icon}
      onClick={onClick}
      {...options}
    />
  );

  return (
    <div className="-ms-1.5 mt-3 flex items-center gap-1">
      {answered ? (
        <>
          {action(
            tc("copyAnswer"),
            view.isCopied ? (
              <Check aria-hidden="true" className={ICON} />
            ) : (
              <Copy aria-hidden="true" className={ICON} />
            ),
            () => handlers.copyAnswer(turn),
            {
              title: view.isCopied ? tc("copiedTooltip") : tc("copyAnswer"),
              className: view.isCopied ? "text-app-accent!" : undefined,
            },
          )}
          {action(
            tc("shareAnswer"),
            <Share aria-hidden="true" className={ICON} />,
            () => handlers.shareAnswer(messageId),
          )}
        </>
      ) : null}
      {view.feedbackEnabled ? (
        <>
          {action(
            tc("markHelpful"),
            <ThumbsUp aria-hidden="true" className={ICON} />,
            () => handlers.rateHelpful(messageId),
            {
              "aria-pressed": view.feedbackRating === "up",
              className:
                view.feedbackRating === "up" ? "text-app-success!" : undefined,
            },
          )}
          {action(
            tc("reportIssue"),
            <ThumbsDown aria-hidden="true" className={ICON} />,
            () => handlers.reportIssue(messageId),
            {
              "aria-pressed": view.feedbackRating === "down",
              className:
                view.feedbackRating === "down" ? "text-app-danger!" : undefined,
            },
          )}
        </>
      ) : null}
      {view.isLatestTurn
        ? action(
            tc("regenerateAnswer"),
            <RotateCw aria-hidden="true" className={ICON} />,
            () => handlers.regenerate(turn.question),
            { disabled: view.regenerateDisabled },
          )
        : null}
      {answered ? <RepeatQuestionButton question={turn.question} /> : null}
      {answered ? (
        <button
          type="button"
          aria-label={tc("explainAnswer")}
          aria-expanded={view.isTrustPanelOpen}
          onClick={() => handlers.toggleTrustPanel(messageId)}
          className="app-focus text-app-ink-muted hover:bg-app-muted hover:text-app-ink ms-1 inline-flex h-7 items-center gap-1.5 rounded-lg px-2 text-sm transition-colors"
        >
          <Info aria-hidden="true" className={ICON} />
          {tc("explainAnswerShort")}
        </button>
      ) : null}
      {view.isCopied ? (
        <span role="status" className="text-app-ink-muted text-xs">
          {tc("copiedTooltip")}
        </span>
      ) : null}
    </div>
  );
}
