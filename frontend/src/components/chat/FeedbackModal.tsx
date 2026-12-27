"use client";

import { useState } from "react";

import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Overlay";
import type { FeedbackCategory, FeedbackReason } from "@/lib/api/feedback";

type Props = {
  existingReason: FeedbackReason | null | undefined;
  existingCategory: FeedbackCategory | null | undefined;
  existingComment: string | null | undefined;
  isSubmitting: boolean;
  isDeleting: boolean;
  onSubmit: (
    reason: FeedbackReason | null,
    comment: string | null,
    category: FeedbackCategory | null,
  ) => void;
  onDelete: () => void;
  onClose: () => void;
};

const REASONS: FeedbackReason[] = [
  "wrong_citation",
  "hallucination",
  "outdated_source",
  "missing_document",
  "unsafe_content",
  "other",
];

const CATEGORIES: FeedbackCategory[] = [
  "wrong_answer",
  "bad_citation",
  "missing_citation",
  "missing_source",
  "outdated_source",
  "hallucination_risk",
  "conflict_not_detected",
  "unclear_answer",
  "should_have_said_not_found",
];

export function FeedbackModal({
  existingReason,
  existingCategory,
  existingComment,
  isSubmitting,
  isDeleting,
  onSubmit,
  onDelete,
  onClose,
}: Props) {
  const t = useTranslations("chat.feedback");
  const [reason, setReason] = useState<FeedbackReason | null>(
    existingReason ?? null,
  );
  const [category, setCategory] = useState<FeedbackCategory | null>(
    existingCategory ?? null,
  );
  const [comment, setComment] = useState(existingComment ?? "");

  const isEditing =
    existingReason != null ||
    existingCategory != null ||
    existingComment != null;
  const isBusy = isSubmitting || isDeleting;

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    onSubmit(reason, comment.trim() || null, category);
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={isEditing ? t("title.edit") : t("title.new")}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {/* Structured category - F303 */}
        <div>
          <p
            id="feedback-category-label"
            className="text-app-ink mb-2 text-sm font-medium"
          >
            {t("issueType")}
          </p>
          <fieldset
            aria-labelledby="feedback-category-label"
            className="space-y-1"
          >
            <legend className="sr-only">{t("categoryLegend")}</legend>
            {CATEGORIES.map((value) => (
              <label
                key={value}
                className="text-app-ink hover:bg-app-subtle flex cursor-pointer items-start gap-2.5 rounded-lg px-3 py-2 text-sm"
              >
                <input
                  type="radio"
                  name="category"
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
                    - {t(`categoryDescriptions.${value}`)}
                  </span>
                </span>
              </label>
            ))}
            <label className="text-app-ink-muted hover:bg-app-subtle flex cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2 text-sm">
              <input
                type="radio"
                name="category"
                value=""
                checked={category === null}
                onChange={() => setCategory(null)}
                className="accent-app-accent"
              />
              {t("noneOfAbove")}
            </label>
          </fieldset>
        </div>

        {/* Legacy reason - kept for backward compatibility */}
        <details className="border-app-border rounded-lg border">
          <summary className="text-app-ink-muted hover:text-app-ink cursor-pointer px-3 py-2 text-sm font-medium">
            {t("additionalClassification")}
          </summary>
          <div className="px-3 pb-3">
            <fieldset className="space-y-1.5">
              <legend className="sr-only">{t("legacyLegend")}</legend>
              {REASONS.map((value) => (
                <label
                  key={value}
                  className="text-app-ink hover:bg-app-subtle flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm"
                >
                  <input
                    type="radio"
                    name="reason"
                    value={value}
                    checked={reason === value}
                    onChange={() => setReason(value)}
                    className="accent-app-accent"
                  />
                  {t(`reasons.${value}`)}
                </label>
              ))}
              <label className="text-app-ink-muted hover:bg-app-subtle flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm">
                <input
                  type="radio"
                  name="reason"
                  value=""
                  checked={reason === null}
                  onChange={() => setReason(null)}
                  className="accent-app-accent"
                />
                {t("noneSkip")}
              </label>
            </fieldset>
          </div>
        </details>

        <div>
          <label
            htmlFor="feedback-comment"
            className="text-app-ink mb-1 block text-sm font-medium"
          >
            {t("details")}
          </label>
          <textarea
            id="feedback-comment"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            maxLength={1000}
            rows={3}
            placeholder={t("placeholder")}
            aria-describedby="feedback-comment-count"
            className="border-app-border-control bg-app-surface text-app-ink placeholder-app-ink-subtle focus:border-app-accent focus:ring-app-accent w-full resize-none rounded-lg border px-3 py-2 text-sm outline-none focus:ring-1"
          />
          <p
            id="feedback-comment-count"
            aria-live="polite"
            aria-atomic="true"
            className="text-app-ink-subtle mt-0.5 text-end text-xs"
          >
            {comment.length}/1000
          </p>
        </div>

        <div className="flex flex-wrap justify-end gap-2">
          {isEditing ? (
            <span className="me-auto">
              <Button variant="ghost" onClick={onDelete} disabled={isBusy}>
                {isDeleting ? t("removing") : t("remove")}
              </Button>
            </span>
          ) : null}
          <Button onClick={onClose} disabled={isBusy}>
            {t("cancel")}
          </Button>
          <Button type="submit" variant="primary" disabled={isBusy}>
            {isSubmitting ? t("submitting") : t("submit")}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
