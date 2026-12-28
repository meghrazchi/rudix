"use client";

import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { useCategoryLabel } from "@/components/admin/insights/use-category-label";
import { useFigures } from "@/components/admin/insights/use-figures";
import { ReportLink } from "@/components/reports/ReportLink";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import {
  getAnswerQualityDetail,
  type AnswerQualityDetail,
} from "@/lib/api/answer-quality";

/** Problem of an answer in words; unknown ones lose only their underscores. */
export function useWarningLabel(): (warning: string) => string {
  const t = useTranslations("reports.quality.warnings");
  return (warning) =>
    t.has(warning) ? t(warning) : warning.replaceAll("_", " ");
}

/** One answer with its sources; only sources the reader may open are listed. */
export function AnswerDrawer({
  id,
  onClose,
}: {
  id: string;
  onClose: () => void;
}) {
  const t = useTranslations("reports.quality");
  const detail = useQuery({
    queryKey: ["reports", "answer-quality", "detail", id],
    queryFn: () => getAnswerQualityDetail(id),
  });
  return (
    <Drawer open size="lg" onClose={onClose} title={t("answer")}>
      <SectionState
        isLoading={detail.isPending}
        error={detail.error}
        onRetry={() => void detail.refetch()}
      >
        {detail.data ? <Answer detail={detail.data} /> : null}
      </SectionState>
    </Drawer>
  );
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-app-ink text-sm font-semibold">{title}</h3>
      <div className="text-app-ink-muted mt-1 text-sm break-words whitespace-pre-wrap">
        {children}
      </div>
    </section>
  );
}

function Answer({ detail }: { detail: AnswerQualityDetail }) {
  const t = useTranslations("reports.quality");
  const figures = useFigures();
  const warningLabel = useWarningLabel();
  const category = useCategoryLabel();
  const share = (value: number | null) =>
    value === null ? null : figures.percent(value);
  const feedback = [
    detail.feedback_category ? category(detail.feedback_category) : null,
    detail.feedback_comment,
  ].filter(Boolean);
  return (
    <div className="space-y-6">
      <Part title={t("question")}>{detail.question}</Part>
      <Part title={t("answer")}>{detail.final_answer}</Part>
      <FactList
        inDrawer
        facts={[
          { label: t("person"), value: detail.user_name },
          { label: t("confidence"), value: share(detail.confidence) },
          { label: t("support"), value: share(detail.citation_support_score) },
        ]}
      />
      <Part title={t("problems")}>
        {detail.warnings.map(warningLabel).join(", ") || t("none")}
      </Part>
      <Part title={t("reasons")}>
        {detail.confidence_reasons.map(warningLabel).join(", ") || t("none")}
      </Part>
      <Part title={t("sources")}>
        {detail.sources.length > 0 ? (
          <ul className="space-y-1">
            {detail.sources.map((source) => (
              <li key={`${source.document_id}-${source.page_number}`}>
                {[
                  source.document_name,
                  source.page_number
                    ? t("page", { page: source.page_number })
                    : null,
                  source.collection_name,
                ]
                  .filter(Boolean)
                  .join(", ")}
              </li>
            ))}
          </ul>
        ) : (
          t("none")
        )}
      </Part>
      <Part title={t("feedback")}>{feedback.join(": ") || t("none")}</Part>
      {detail.review_item_id || detail.related_evaluation_case_id ? (
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          {detail.review_item_id ? (
            <ReportLink href="/admin/insights/feedback">
              {t("openFeedback")}
            </ReportLink>
          ) : null}
          {detail.related_evaluation_case_id ? (
            <ReportLink href="/evaluations">{t("openEvaluation")}</ReportLink>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
