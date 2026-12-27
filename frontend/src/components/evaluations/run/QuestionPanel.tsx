"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Facts } from "@/components/admin/kit/Section";
import type { QuestionRow } from "@/components/evaluations/run/question-row";
import { ReviewForm } from "@/components/evaluations/run/ReviewForm";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { LazyDisclosure } from "@/components/evaluations/shared/LazyDisclosure";
import {
  useMetricName,
  useSecondsText,
} from "@/components/evaluations/shared/metrics";
import { useScoreText } from "@/components/evaluations/shared/words";
import { Drawer } from "@/components/ui/Overlay";
import {
  record,
  records,
  text,
  type JsonRecord,
} from "@/lib/evaluations/run-format";

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-app-ink mb-1.5 font-semibold">{title}</h3>
      {children}
    </section>
  );
}

function Sources({ chunks }: { chunks: JsonRecord[] }) {
  const t = useTranslations("evaluations.questionPanel");
  return (
    <ul className="space-y-3">
      {chunks.map((chunk, index) => {
        const page = chunk.page_number;
        const documentId = text(chunk.document_id);
        const name = text(chunk.filename) || t("document");
        const label =
          typeof page === "number" ? t("sourcePage", { name, page }) : name;
        const query = new URLSearchParams({ chunk_id: text(chunk.chunk_id) });
        return (
          <li key={index}>
            {documentId ? (
              <Link
                href={`/documents/${encodeURIComponent(documentId)}?${query}`}
                className="app-focus text-app-accent rounded font-medium hover:underline"
              >
                <bdi>{label}</bdi>
              </Link>
            ) : (
              <bdi>{label}</bdi>
            )}
            {text(chunk.text_snippet) ? (
              <p dir="auto" className="text-app-ink-muted mt-1">
                {text(chunk.text_snippet)}
              </p>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

function Judge({
  verdicts,
  restricted,
}: {
  verdicts: JsonRecord;
  restricted: boolean;
}) {
  const t = useTranslations("evaluations.questionPanel");
  const metricName = useMetricName();
  const scoreText = useScoreText();
  return (
    <ul className="space-y-3">
      {Object.entries(verdicts).map(([name, value]) => {
        const verdict = record(value);
        return (
          <li key={name}>
            <p className="text-app-ink font-medium">
              {metricName(name)}: {scoreText(verdict.score)}
            </p>
            {text(verdict.error) ? (
              <p className="text-app-ink-muted">{text(verdict.error)}</p>
            ) : null}
            {restricted ? null : (
              <>
                {text(verdict.rationale) ? (
                  <p dir="auto" className="text-app-ink-muted">
                    {text(verdict.rationale)}
                  </p>
                ) : null}
                <ul className="mt-1 list-disc ps-5">
                  {records(verdict.claims).map((claim, index) => (
                    <li key={index} dir="auto">
                      {claim.supported ? t("supported") : t("unsupported")}{" "}
                      {text(claim.claim)}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** One question: what was answered, from which sources, and how it was scored. */
export function QuestionPanel({
  runId,
  row,
  reviewable,
  onClose,
}: {
  runId: string;
  row: QuestionRow;
  reviewable: boolean;
  onClose: () => void;
}) {
  const t = useTranslations("evaluations.questionPanel");
  const metricName = useMetricName();
  const scoreText = useScoreText();
  const seconds = useSecondsText();
  const { canManage } = useEvaluationAccess();
  const { details, scores, item } = row;
  const verdicts = record(record(details.judge).metrics);
  const cited = records(details.citations);
  const found = records(details.retrieved_chunks);
  const used = records(details.selected_chunks);
  const reviews = item?.reviews ?? [];

  return (
    <Drawer
      open
      size="lg"
      title={t("title")}
      description={<bdi>{row.question}</bdi>}
      onClose={onClose}
    >
      <div className="space-y-6">
        {row.problem ? (
          <Part title={t("problem")}>
            <p dir="auto">{row.problem}</p>
          </Part>
        ) : null}
        <Part title={t("answer")}>
          {row.restricted ? (
            <p className="text-app-ink-muted">{t("restricted")}</p>
          ) : (
            <p dir="auto" className="whitespace-pre-wrap">
              {row.answer || t("noAnswer")}
            </p>
          )}
        </Part>
        <Facts
          items={[
            {
              label: metricName("retrieval_score"),
              value: scoreText(scores.retrieval),
            },
            {
              label: metricName("citation_accuracy_score"),
              value: scoreText(scores.citations),
            },
            {
              label: metricName("faithfulness_score"),
              value: scoreText(scores.faithfulness),
            },
            {
              label: metricName("answer_relevance_score"),
              value: scoreText(scores.relevance),
            },
            { label: t("time"), value: seconds(row.durationMs) },
            ...(item && item.attempt > 1
              ? [{ label: t("attempts"), value: item.attempt }]
              : []),
          ]}
        />
        {cited.length ? (
          <Part title={t("citations")}>
            <Sources chunks={cited} />
          </Part>
        ) : null}
        {Object.keys(verdicts).length ? (
          <Part title={t("judge")}>
            <Judge verdicts={verdicts} restricted={row.restricted} />
          </Part>
        ) : null}
        {reviews.length ? (
          <Part title={t("reviews")}>
            <ul className="space-y-2">
              {reviews.map((review) => (
                <li key={review.metric}>
                  {t("review", {
                    metric: metricName(review.metric),
                    score: scoreText(review.override_score),
                    before: scoreText(review.judge_score),
                  })}{" "}
                  <bdi className="text-app-ink-muted">{review.reason}</bdi>
                </li>
              ))}
            </ul>
          </Part>
        ) : null}
        <div>
          {used.length ? (
            <LazyDisclosure label={t("used", { count: used.length })}>
              <Sources chunks={used} />
            </LazyDisclosure>
          ) : null}
          {found.length ? (
            <LazyDisclosure label={t("found", { count: found.length })}>
              <Sources chunks={found} />
            </LazyDisclosure>
          ) : null}
          {canManage && reviewable && item && !row.restricted ? (
            <LazyDisclosure label={t("correct")}>
              <ReviewForm runId={runId} itemId={item.item_id} />
            </LazyDisclosure>
          ) : null}
        </div>
      </div>
    </Drawer>
  );
}
