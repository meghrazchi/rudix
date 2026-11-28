// Answer text for chat and shared pages (R05-12). With
// NEXT_PUBLIC_CHAT_RICH_ANSWERS on, the Markdown renderer loads on demand
// (React.lazy); until it arrives, and whenever the flag is off, the answer
// renders as plain text with the same typography as before.

import { lazy, Suspense } from "react";
import type { ReactNode } from "react";

import type { RichAnswerProps } from "@/components/chat/rich-answer/RichAnswer";
import { isChatRichAnswersEnabled } from "@/lib/runtime-config";

const loadRichAnswer = () => import("@/components/chat/rich-answer/RichAnswer");

const RichAnswer = lazy(loadRichAnswer);

/** Starts loading the renderer early (e.g. when a question is sent). */
export function preloadRichAnswer(): void {
  if (isChatRichAnswersEnabled()) void loadRichAnswer();
}

export type AnswerTextProps = RichAnswerProps;

export function PlainAnswerText({
  text,
  className,
  containerProps,
  trailing,
}: Pick<
  AnswerTextProps,
  "text" | "className" | "containerProps" | "trailing"
>): ReactNode {
  return (
    <p {...containerProps} className={`${className} whitespace-pre-wrap`}>
      {text}
      {trailing}
    </p>
  );
}

export function AnswerText(props: AnswerTextProps): ReactNode {
  const plain = <PlainAnswerText {...props} />;
  if (!isChatRichAnswersEnabled()) return plain;
  return (
    <Suspense fallback={plain}>
      <RichAnswer {...props} />
    </Suspense>
  );
}
