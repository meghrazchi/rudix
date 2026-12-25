"use client";

import { useTranslations } from "next-intl";

import type { RunItem } from "@/lib/api/evaluation-runs";
import {
  record,
  records,
  score,
  text,
  type JsonRecord,
} from "@/lib/evaluations/run-format";

import { ReviewForm } from "./ReviewForm";
import { buttonClass, useCanManage } from "./ui";

function source(chunk: JsonRecord): string {
  const page = chunk.page_number;
  return `${text(chunk.filename) || text(chunk.document_id)}${
    typeof page === "number" ? ` (p. ${page})` : ""
  }`;
}

function Sources({ title, chunks }: { title: string; chunks: JsonRecord[] }) {
  if (!chunks.length) {
    return null;
  }
  return (
    <div>
      <h4 className="font-medium">{title}</h4>
      <ul className="list-disc ps-5">
        {chunks.map((chunk, index) => (
          <li key={`${text(chunk.chunk_id)}-${index}`}>
            <bdi>{source(chunk)}</bdi>
            {text(chunk.text_snippet) ? (
              <p dir="auto">{text(chunk.text_snippet)}</p>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** One item: answer, sources, judge verdicts, timing, error and human reviews. */
export function RunItemPanel({
  runId,
  item,
  reviewable,
  onClose,
}: {
  runId: string;
  item: RunItem;
  reviewable: boolean;
  onClose: () => void;
}) {
  const t = useTranslations("evaluations.runCenter.item");
  const canManage = useCanManage();
  const details = record(item.result?.details);
  const judged = record(record(details.judge).metrics);
  const restricted = item.answer_restricted === true;

  return (
    <section
      aria-label={t("title")}
      className="border-foreground/15 mt-3 flex flex-col gap-2 rounded border p-3 text-sm"
    >
      <div className="flex items-start justify-between gap-2">
        <h3 className="font-semibold">
          <bdi>{item.question}</bdi>
        </h3>
        <button type="button" className={buttonClass} onClick={onClose}>
          {t("close")}
        </button>
      </div>
      {item.error_code ? (
        <p>
          {t("error")}: <code>{item.error_code}</code>
        </p>
      ) : null}
      <div>
        <h4 className="font-medium">{t("answer")}</h4>
        {restricted ? (
          <p role="note">{t("restricted")}</p>
        ) : (
          <p dir="auto" className="whitespace-pre-wrap">
            {item.result?.generated_answer || t("noAnswer")}
          </p>
        )}
      </div>
      <p>
        {t("timing", {
          duration: item.duration_ms ?? 0,
          attempt: item.attempt,
        })}
      </p>
      <Sources title={t("citations")} chunks={records(details.citations)} />
      <Sources
        title={t("selected")}
        chunks={records(details.selected_chunks)}
      />
      <Sources
        title={t("retrieved")}
        chunks={records(details.retrieved_chunks)}
      />
      {Object.keys(judged).length ? (
        <div>
          <h4 className="font-medium">{t("judge")}</h4>
          <ul className="list-disc ps-5">
            {Object.entries(judged).map(([name, value]) => {
              const verdict = record(value);
              return (
                <li key={name}>
                  <code>{name}</code>: {score(verdict.score)}
                  {text(verdict.error) ? ` (${text(verdict.error)})` : ""}
                  {restricted ? null : (
                    <>
                      <p dir="auto">{text(verdict.rationale)}</p>
                      <ul className="ps-4">
                        {records(verdict.claims).map((claim, index) => (
                          <li key={index} dir="auto">
                            {claim.supported
                              ? t("supported")
                              : t("unsupported")}
                            : {text(claim.claim)}
                          </li>
                        ))}
                      </ul>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
      {item.reviews?.length ? (
        <div>
          <h4 className="font-medium">{t("reviews")}</h4>
          <ul className="list-disc ps-5">
            {item.reviews.map((review) => (
              <li key={review.metric}>
                <code>{review.metric}</code>: {score(review.override_score)} (
                {t("judgeScore")} {score(review.judge_score)}){" "}
                <bdi>{review.reason}</bdi>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {canManage && reviewable && !restricted ? (
        <ReviewForm runId={runId} itemId={item.item_id} />
      ) : null}
    </section>
  );
}
