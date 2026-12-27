"use client";

import { useState } from "react";

import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Overlay";
import type { FeedbackCategory } from "@/lib/api/feedback";

export type TrustPanelCitationRef = {
  document_id: string;
  chunk_id: string;
  title: string;
};

export type TrustPanelFeedbackPayload = {
  category: FeedbackCategory | null;
  comment: string | null;
  selectedCitationIds: string[];
  traceId: string | null;
  trustScore: number | null;
  trustLevel: string | null;
};

type Props = {
  /** Warnings active in the trust panel - used to suggest a category. */
  activeWarnings: string[];
  citations: TrustPanelCitationRef[];
  traceId: string | null;
  trustScore: number | null;
  trustLevel: string | null;
  isSubmitting: boolean;
  onSubmit: (payload: TrustPanelFeedbackPayload) => void;
  onClose: () => void;
};

const TRUST_PANEL_CATEGORIES: {
  value: FeedbackCategory;
  warningKeywords: string[];
}[] = [
  {
    value: "wrong_answer",
    warningKeywords: ["verification failed", "unsupported", "hallucin"],
  },
  {
    value: "bad_citation",
    warningKeywords: ["citation validation failed"],
  },
  {
    value: "missing_citation",
    warningKeywords: [],
  },
  {
    value: "missing_source",
    warningKeywords: ["missing source", "missing document"],
  },
  {
    value: "outdated_source",
    warningKeywords: ["stale", "expired", "outdated", "deprecated"],
  },
  {
    value: "hallucination_risk",
    warningKeywords: ["hallucin", "unsupported", "unsupported claim"],
  },
  {
    value: "conflict_not_detected",
    warningKeywords: ["conflict", "disagree"],
  },
  {
    value: "unclear_answer",
    warningKeywords: ["low confidence", "weak"],
  },
  {
    value: "should_have_said_not_found",
    warningKeywords: ["not_found", "no context", "should have said not found"],
  },
];

const TRUST_DESCRIPTION_KEYS = new Set<FeedbackCategory>([
  "bad_citation",
  "missing_source",
  "outdated_source",
  "conflict_not_detected",
  "should_have_said_not_found",
]);

function inferCategory(warnings: string[]): FeedbackCategory | null {
  const lc = warnings.map((w) => w.toLowerCase()).join(" ");
  for (const cat of TRUST_PANEL_CATEGORIES) {
    if (cat.warningKeywords.some((kw) => lc.includes(kw))) {
      return cat.value;
    }
  }
  return null;
}

export function TrustPanelFeedbackModal({
  activeWarnings,
  citations,
  traceId,
  trustScore,
  trustLevel,
  isSubmitting,
  onSubmit,
  onClose,
}: Props) {
  const t = useTranslations("chat.feedback");
  const [category, setCategory] = useState<FeedbackCategory | null>(() =>
    inferCategory(activeWarnings),
  );
  const [selectedCitationIds, setSelectedCitationIds] = useState<string[]>([]);
  const [comment, setComment] = useState("");

  function toggleCitation(docId: string) {
    setSelectedCitationIds((prev) =>
      prev.includes(docId)
        ? prev.filter((id) => id !== docId)
        : [...prev, docId],
    );
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    onSubmit({
      category,
      comment: comment.trim() || null,
      selectedCitationIds,
      traceId,
      trustScore,
      trustLevel,
    });
  }

  return (
    <Dialog open onClose={onClose} title={t("trust.title")}>
      <form onSubmit={handleSubmit} className="space-y-4">
        {/* Category picker */}
        <div>
          <p
            id="trust-feedback-category-label"
            className="text-app-ink mb-2 text-sm font-medium"
          >
            {t("trust.question")}
          </p>
          <fieldset
            aria-labelledby="trust-feedback-category-label"
            className="space-y-1"
          >
            <legend className="sr-only">{t("trust.categoryLegend")}</legend>
            {TRUST_PANEL_CATEGORIES.map(({ value }) => (
              <label
                key={value}
                className="text-app-ink hover:bg-app-subtle flex cursor-pointer items-start gap-2.5 rounded-lg px-3 py-2 text-sm"
              >
                <input
                  type="radio"
                  name="trust-category"
                  value={value}
                  checked={category === value}
                  onChange={() => setCategory(value)}
                  className="accent-app-accent mt-0.5"
                />
                <span>
                  <span className="font-medium">
                    {t(`categoryLabels.${value}`)}
                  </span>
                  <span className="text-app-ink-muted ms-1">
                    -{" "}
                    {TRUST_DESCRIPTION_KEYS.has(value)
                      ? t(`trustCategoryDescriptions.${value}`)
                      : t(`categoryDescriptions.${value}`)}
                  </span>
                </span>
              </label>
            ))}
            <label className="text-app-ink-muted hover:bg-app-subtle flex cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2 text-sm">
              <input
                type="radio"
                name="trust-category"
                value=""
                checked={category === null}
                onChange={() => setCategory(null)}
                className="accent-app-accent"
              />
              {t("trust.otherNotListed")}
            </label>
          </fieldset>
        </div>

        {/* Citation selection */}
        {citations.length > 0 && (
          <div>
            <p className="text-app-ink mb-2 text-sm font-medium">
              {t("trust.flagSources")}
            </p>
            <div className="border-app-border bg-app-surface max-h-36 space-y-1 overflow-y-auto rounded-lg border p-2">
              {citations.map((cit) => (
                <label
                  key={`${cit.document_id}:${cit.chunk_id}`}
                  className="text-app-ink hover:bg-app-subtle flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-xs"
                >
                  <input
                    type="checkbox"
                    checked={selectedCitationIds.includes(cit.document_id)}
                    onChange={() => toggleCitation(cit.document_id)}
                    className="accent-app-accent"
                  />
                  <span className="truncate">{cit.title}</span>
                </label>
              ))}
            </div>
          </div>
        )}

        {/* Comment */}
        <div>
          <label
            htmlFor="trust-feedback-comment"
            className="text-app-ink mb-1 block text-sm font-medium"
          >
            {t("details")}
          </label>
          <textarea
            id="trust-feedback-comment"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            maxLength={1000}
            rows={3}
            placeholder={t("trust.placeholder")}
            aria-describedby="trust-feedback-comment-count"
            className="border-app-border-control bg-app-surface text-app-ink placeholder-app-ink-subtle focus:border-app-accent focus:ring-app-accent w-full resize-none rounded-lg border px-3 py-2 text-sm outline-none focus:ring-1"
          />
          <p
            id="trust-feedback-comment-count"
            aria-live="polite"
            aria-atomic="true"
            className="text-app-ink-subtle mt-0.5 text-end text-xs"
          >
            {comment.length}/1000
          </p>
        </div>

        {/* Trace context badge */}
        {traceId && (
          <p className="text-app-ink-subtle text-xs">
            {t.rich("trust.traceId", {
              id: traceId,
              mono: (chunks) => <span className="font-mono">{chunks}</span>,
            })}
          </p>
        )}

        <div className="flex justify-end gap-2">
          <Button onClick={onClose} disabled={isSubmitting}>
            {t("cancel")}
          </Button>
          <Button type="submit" variant="primary" disabled={isSubmitting}>
            {isSubmitting ? t("trust.reporting") : t("trust.report")}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
