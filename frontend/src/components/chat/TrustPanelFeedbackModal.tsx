"use client";

import { useRef, useState } from "react";

import { useTranslations } from "next-intl";

import type { FeedbackCategory } from "@/lib/api/feedback";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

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
  /** Warnings active in the trust panel — used to suggest a category. */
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
  const dialogRef = useRef<HTMLDivElement>(null);
  const overlayRef = useRef<HTMLDivElement>(null);

  const [category, setCategory] = useState<FeedbackCategory | null>(() =>
    inferCategory(activeWarnings),
  );
  const [selectedCitationIds, setSelectedCitationIds] = useState<string[]>([]);
  const [comment, setComment] = useState("");

  useOverlayFocus({
    isOpen: true,
    containerRef: dialogRef,
    onClose,
    autofocusSelector: "[data-overlay-autofocus='true']",
  });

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
    <div
      ref={overlayRef}
      className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center p-4"
      onClick={(e) => {
        if (e.target === overlayRef.current) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="trust-feedback-modal-title"
        className="border-app-border bg-app-surface w-full max-w-md rounded-lg border"
      >
        {/* Header */}
        <div className="border-app-border flex items-center justify-between border-b px-5 py-4">
          <div className="flex items-center gap-2">
            <span
              className="material-symbols-outlined text-app-danger text-[16px]"
              aria-hidden="true"
            >
              flag
            </span>
            <h2
              id="trust-feedback-modal-title"
              className="text-app-ink text-base font-semibold"
            >
              {t("trust.title")}
            </h2>
          </div>
          <button
            type="button"
            data-overlay-autofocus="true"
            onClick={onClose}
            aria-label={t("trust.closeAria")}
            className="text-app-ink-muted hover:bg-app-subtle hover:text-app-ink focus-visible:ring-app-accent rounded-lg p-1 focus-visible:ring-2 focus-visible:outline-none"
          >
            <span
              className="material-symbols-outlined text-[20px]"
              aria-hidden="true"
            >
              close
            </span>
          </button>
        </div>

        {/* Body */}
        <form onSubmit={handleSubmit} className="space-y-4 px-5 py-4">
          {/* Category picker */}
          <div>
            <p
              id="trust-feedback-category-label"
              className="text-app-ink mb-2 text-xs font-medium"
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
                      —{" "}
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
              <p className="text-app-ink mb-2 text-xs font-medium">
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
              className="text-app-ink mb-1 block text-xs font-medium"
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

          {/* Footer */}
          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              className="border-app-border-control text-app-ink-muted hover:bg-app-subtle focus-visible:ring-app-accent rounded-lg border px-3 py-1.5 text-xs focus-visible:ring-2 focus-visible:outline-none disabled:opacity-50"
            >
              {t("cancel")}
            </button>
            <button
              type="submit"
              disabled={isSubmitting}
              className="bg-app-danger text-app-on-accent hover:bg-app-danger focus-visible:ring-app-danger rounded-lg px-3 py-1.5 text-xs font-medium focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:outline-none disabled:opacity-50"
            >
              {isSubmitting ? t("trust.reporting") : t("trust.report")}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
