"use client";

import { useId, useState } from "react";
import { ChevronDown } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { CitationPreviewDrawer } from "@/components/chat/DocumentPreviewModal";
import { StatusText } from "@/components/documents/StatusText";
import { KnowledgeCardActions } from "@/components/verified-answers/KnowledgeCardActions";
import type {
  CitationResponse,
  VerifiedAnswerResponse,
} from "@/lib/api/verified-answers";

import { answerTone, parseTags } from "./verified-answers-format";

const SNIPPET_LENGTH = 120;

type Props = {
  answer: VerifiedAnswerResponse;
  queryKey: unknown[];
  showActions?: boolean;
  /** Shows the whole answer from the start. */
  defaultOpen?: boolean;
  onDuplicated?: (newAnswerId: string) => void;
};

/** Sources of the answer; each opens its document at the cited place. */
function Sources({ citations }: { citations: CitationResponse[] }) {
  const t = useTranslations("verifiedAnswers.card");
  const [preview, setPreview] = useState<{
    citations: CitationResponse[];
    initialIndex: number;
  } | null>(null);
  return (
    <div>
      <h3 className="text-app-ink text-sm font-medium">{t("sources")}</h3>
      <ol className="text-app-ink-muted mt-1 space-y-1 text-sm">
        {citations.map((citation) => {
          const snippet = citation.text_snippet;
          return (
            <li key={citation.citation_id} className="flex items-start gap-1.5">
              <span className="text-app-ink-subtle">
                {citation.citation_order + 1}.
              </span>
              <button
                type="button"
                onClick={() => {
                  const siblings = citations.filter(
                    (item) => item.document_id === citation.document_id,
                  );
                  // `siblings` always contains the citation itself.
                  setPreview({
                    citations: siblings,
                    initialIndex: siblings.indexOf(citation),
                  });
                }}
                className="app-focus rounded text-start hover:underline"
              >
                <bdi>
                  {snippet
                    ? `“${snippet.slice(0, SNIPPET_LENGTH)}${snippet.length > SNIPPET_LENGTH ? "…" : ""}”`
                    : t("document", { id: citation.document_id.slice(0, 8) })}
                </bdi>
                {citation.page_number ? (
                  <span className="text-app-ink-subtle ms-1">
                    {t("page", { page: citation.page_number })}
                  </span>
                ) : null}
              </button>
            </li>
          );
        })}
      </ol>
      {preview ? (
        <CitationPreviewDrawer
          citations={preview.citations}
          initialIndex={preview.initialIndex}
          onClose={() => setPreview(null)}
        />
      ) : null}
    </div>
  );
}

/** One answer: title and question, with the text and actions underneath. */
export function KnowledgeCard({
  answer,
  queryKey,
  showActions = true,
  defaultOpen = false,
  onDuplicated,
}: Props) {
  const t = useTranslations("verifiedAnswers");
  const [isOpen, setIsOpen] = useState(defaultOpen);
  const panelId = useId();
  const tags = parseTags(answer.tags);
  const dates = [
    answer.expiry_date ? t("card.expires", { date: answer.expiry_date }) : null,
    answer.review_date
      ? t("card.reviewDue", { date: answer.review_date })
      : null,
  ].filter(Boolean);

  return (
    <article aria-label={t("card.label", { title: answer.title })}>
      <h2>
        <button
          type="button"
          aria-expanded={isOpen}
          aria-controls={isOpen ? panelId : undefined}
          onClick={() => setIsOpen((open) => !open)}
          className="app-focus flex w-full items-start gap-3 rounded py-3 text-start"
        >
          <span className="min-w-0 flex-1">
            <span className="text-app-ink block text-sm font-medium">
              <bdi>{answer.title}</bdi>
            </span>
            <span className="text-app-ink-muted mt-0.5 block text-sm font-normal">
              <bdi>{answer.question}</bdi>
            </span>
          </span>
          <span className="shrink-0">
            {answer.is_stale && answer.status !== "deprecated" ? (
              <StatusText label={t("stale")} tone="warning" />
            ) : answer.status === "published" ? null : (
              <StatusText
                label={t(`status.${answer.status}`)}
                tone={answerTone(answer.status)}
              />
            )}
          </span>
          <ChevronDown
            aria-hidden="true"
            className={clsx(
              "text-app-ink-subtle mt-0.5 h-4 w-4 shrink-0 transition-transform",
              isOpen && "rotate-180",
            )}
          />
        </button>
      </h2>

      {isOpen ? (
        <div id={panelId} className="space-y-4 pb-5">
          <div className="max-w-3xl space-y-4">
            {answer.status === "deprecated" ? (
              <p className="text-app-danger text-sm">
                {t("card.deprecatedNote")}
              </p>
            ) : answer.is_stale ? (
              <p className="text-app-warning text-sm">{t("card.staleNote")}</p>
            ) : null}
            <div className="text-app-ink space-y-2 text-sm leading-6">
              {answer.answer_text.split("\n").map((line, index) => (
                <p key={index}>
                  <bdi>{line}</bdi>
                </p>
              ))}
            </div>
            {answer.citations.length > 0 ? (
              <Sources citations={answer.citations} />
            ) : null}
            {tags.length > 0 || dates.length > 0 ? (
              <p className="text-app-ink-muted flex flex-wrap gap-x-3 gap-y-1 text-xs">
                {[...tags, ...dates].map((part) => (
                  <bdi key={part}>{part}</bdi>
                ))}
              </p>
            ) : null}
          </div>
          {showActions ? (
            <KnowledgeCardActions
              answer={answer}
              queryKey={queryKey}
              onDuplicated={onDuplicated}
            />
          ) : null}
        </div>
      ) : null}
    </article>
  );
}
