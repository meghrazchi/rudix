import { useTranslations } from "next-intl";

/** The person's own message, at the end side of the answer column. */
export function ChatQuestion({ text }: { text: string }) {
  const tc = useTranslations("chat.page");
  return (
    <div className="flex justify-end">
      <article className="bg-app-muted max-w-[85%] rounded-xl px-4 py-2.5">
        <p className="sr-only">{tc("questionLabel")}</p>
        <p
          dir="auto"
          className="rudix-chat-scrollbar text-app-ink max-h-72 overflow-y-auto text-[15px] leading-relaxed break-words whitespace-pre-wrap"
        >
          {text}
        </p>
      </article>
    </div>
  );
}
