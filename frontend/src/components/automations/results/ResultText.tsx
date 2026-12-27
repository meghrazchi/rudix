"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import {
  documentHref,
  type TextContent,
} from "@/components/automations/results/part-content";
import { AnswerText } from "@/components/chat/rich-answer/AnswerText";

const NOTICES = [
  "not_found",
  "summary_no_budget",
  "summary_failed",
  "removed_not_counted",
] as const;

/** An answer or a summary with links to its sources, or a fixed sentence. */
export function ResultText({ content }: { content: TextContent }) {
  const t = useTranslations("automations");
  const { role, text = "", citations = [], code } = content;
  if (role === "notice") {
    const notice = NOTICES.find((known) => known === code);
    return notice ? (
      <p className="text-app-ink-muted">{t(`parts.notice.${notice}`)}</p>
    ) : null;
  }
  return (
    <div className="space-y-3">
      <AnswerText
        text={text}
        className="text-app-ink text-sm leading-6 break-words"
        citationCount={Math.max(0, ...citations.map((item) => item.index))}
        renderCitation={(position) => {
          const source = citations.find((item) => item.index === position + 1);
          return source ? (
            <Link
              href={documentHref(source.document_id, source.chunk_id)}
              title={source.filename}
              aria-label={source.filename}
              className="app-focus bg-app-accent-soft text-app-accent mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded px-1 text-[11px] font-medium"
            >
              {source.index}
            </Link>
          ) : null;
        }}
      />
      {citations.length > 0 ? (
        <section aria-label={t("result.sources")}>
          <h3 className="text-app-ink-subtle mb-1">{t("result.sources")}</h3>
          <ol className="space-y-1">
            {citations.map((item) => (
              <li key={item.index} className="flex gap-2">
                <span className="text-app-ink-subtle">{item.index}</span>
                <Link
                  href={documentHref(item.document_id, item.chunk_id)}
                  title={item.snippet}
                  className="app-focus text-app-accent min-w-0 rounded break-words hover:underline"
                >
                  <bdi>
                    {item.page === null
                      ? item.filename
                      : t("result.sourcePage", {
                          name: item.filename,
                          page: item.page,
                        })}
                  </bdi>
                </Link>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
    </div>
  );
}
