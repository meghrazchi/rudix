"use client";

import { useState, type FormEvent } from "react";
import { useTranslations } from "next-intl";

import { ItemPicker } from "@/components/admin/access/ItemPicker";
import {
  CATEGORIES,
  REASONS,
  SEVERITIES,
  type FeedbackFilters,
} from "@/components/admin/feedback-review/feedback-values";
import { useCategoryLabel } from "@/components/admin/insights/use-category-label";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";

const KEYS = [
  "severity",
  "category",
  "reason",
  "model_name",
  "confidence_min",
  "confidence_max",
] as const satisfies readonly (keyof FeedbackFilters)[];
const FORM_ID = "feedback-more-filters";

/** The less used filters, in a dialog; the button says how many are set. */
export function MoreFilters({
  filters,
  onChange,
}: {
  filters: FeedbackFilters;
  onChange: (next: FeedbackFilters) => void;
}) {
  const t = useTranslations("adminFeedbackReview");
  const reasons = useTranslations("chat.feedback.reasons");
  const categoryLabel = useCategoryLabel();
  const [open, setOpen] = useState(false);
  const [document, setDocument] = useState<PickerOption | null>(null);
  const active = [...KEYS, "document_id" as const].filter(
    (key) => filters[key] != null,
  ).length;

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const next: Record<string, unknown> = { ...filters };
    for (const key of KEYS) {
      const value = String(form.get(key)).trim();
      const percent = key === "confidence_min" || key === "confidence_max";
      next[key] = value === "" ? null : percent ? Number(value) / 100 : value;
    }
    onChange({ ...next, document_id: document?.id ?? null });
    setOpen(false);
  }

  const choice = (
    key: "severity" | "category" | "reason",
    label: string,
    options: readonly { value: string; label: string }[],
  ) => (
    <Field label={label}>
      <Select name={key} defaultValue={filters[key] ?? ""}>
        <option value="">{t("filters.any")}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </Select>
    </Field>
  );
  const limit = (key: "confidence_min" | "confidence_max", label: string) => (
    <Field label={label}>
      <Input
        name={key}
        type="number"
        min={0}
        max={100}
        defaultValue={
          filters[key] == null ? "" : Math.round(filters[key] * 100)
        }
      />
    </Field>
  );

  return (
    <>
      <Button
        onClick={() => {
          const id = filters.document_id;
          // The name stays known as long as the filter was picked here.
          if (document?.id !== id) setDocument(id ? { id, name: id } : null);
          setOpen(true);
        }}
      >
        {t("filters.more", { count: active })}
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={t("filters.title")}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>
              {t("actions.cancel")}
            </Button>
            <Button variant="primary" type="submit" form={FORM_ID}>
              {t("actions.apply")}
            </Button>
          </>
        }
      >
        <form id={FORM_ID} onSubmit={apply} className="space-y-4">
          {choice(
            "severity",
            t("fields.severity"),
            SEVERITIES.map((value) => ({
              value,
              label: t(`severities.${value}`),
            })),
          )}
          {choice(
            "category",
            t("fields.category"),
            CATEGORIES.map((value) => ({ value, label: categoryLabel(value) })),
          )}
          {choice(
            "reason",
            t("fields.reason"),
            REASONS.map((value) => ({ value, label: reasons(value) })),
          )}
          <div className="grid gap-4 sm:grid-cols-2">
            {limit("confidence_min", t("fields.minConfidence"))}
            {limit("confidence_max", t("fields.maxConfidence"))}
          </div>
          <Field label={t("fields.model")}>
            <Input name="model_name" defaultValue={filters.model_name ?? ""} />
          </Field>
          <ItemPicker
            kind="document"
            label={t("fields.document")}
            value={document}
            onSelect={setDocument}
          />
        </form>
      </Dialog>
    </>
  );
}
