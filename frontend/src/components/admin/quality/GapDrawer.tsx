"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { useFigures } from "@/components/admin/insights/use-figures";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select, Textarea } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  convertKnowledgeGap,
  updateKnowledgeGap,
  type GapStatus,
  type KnowledgeGapResponse,
} from "@/lib/api/query-analytics";

export const GAP_STATUSES: readonly GapStatus[] = [
  "open",
  "in_review",
  "resolved",
  "dismissed",
];
const TARGETS = ["doc_request", "eval_case", "review_task"] as const;

/** One topic without a good answer: what it is, what to do, its status. */
export function GapDrawer({
  gap,
  onClose,
}: {
  gap: KnowledgeGapResponse;
  onClose: () => void;
}) {
  const t = useTranslations("answerQuality.gaps");
  const figures = useFigures();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<GapStatus>(gap.status);
  const [notes, setNotes] = useState(gap.reviewer_notes ?? "");
  const done = () => {
    void queryClient.invalidateQueries({
      queryKey: queryKeys.queryAnalytics.all,
    });
    onClose();
  };
  const save = useMutation({
    mutationFn: () =>
      updateKnowledgeGap(gap.gap_id, {
        status,
        reviewer_notes: notes.trim() || null,
      }),
    onSuccess: done,
  });
  const convert = useMutation({
    mutationFn: (target: (typeof TARGETS)[number]) =>
      convertKnowledgeGap(gap.gap_id, { target }),
    onSuccess: done,
  });
  const error = save.error ?? convert.error;
  const pending = save.isPending || convert.isPending;

  return (
    <Drawer
      open
      onClose={onClose}
      title={gap.topic_label}
      description={gap.description}
      footer={
        <>
          <Button onClick={onClose}>{t("cancel")}</Button>
          <Button
            variant="primary"
            loading={save.isPending}
            disabled={pending}
            onClick={() => save.mutate()}
          >
            {t("save")}
          </Button>
        </>
      }
    >
      <div className="space-y-6">
        {gap.example_query ? (
          <div>
            <h3 className="text-app-ink-muted text-sm">{t("example")}</h3>
            <p dir="auto" className="text-app-ink mt-1 text-base">
              {gap.example_query}
            </p>
          </div>
        ) : null}
        <FactList
          inDrawer
          facts={[
            { label: t("reason"), value: t(`types.${gap.gap_type}`) },
            { label: t("asked"), value: figures.number(gap.occurrence_count) },
            {
              label: t("confidence"),
              value:
                gap.avg_confidence === null
                  ? null
                  : figures.percent(gap.avg_confidence),
            },
            { label: t("foundBy"), value: t(`sources.${gap.gap_source}`) },
          ]}
        />
        {gap.converted_to ? (
          <p className="text-app-ink-muted text-sm">
            {t(`converted.${gap.converted_to}`)}
          </p>
        ) : (
          <div>
            <h3 className="text-app-ink mb-2 text-sm font-medium">
              {t("nextStep")}
            </h3>
            <div className="flex flex-wrap gap-2">
              {TARGETS.map((target) => (
                <Button
                  key={target}
                  size="sm"
                  disabled={pending}
                  loading={convert.isPending && convert.variables === target}
                  onClick={() => convert.mutate(target)}
                >
                  {t(`convert.${target}`)}
                </Button>
              ))}
            </div>
          </div>
        )}
        <Field label={t("status")}>
          <Select
            value={status}
            onChange={(event) => setStatus(event.target.value as GapStatus)}
          >
            {GAP_STATUSES.map((option) => (
              <option key={option} value={option}>
                {t(`statuses.${option}`)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("notes")}>
          <Textarea
            rows={3}
            maxLength={4000}
            value={notes}
            onChange={(event) => setNotes(event.target.value)}
          />
        </Field>
        {error ? (
          <p role="alert" className="text-app-danger text-sm">
            {getApiErrorMessage(error)}
          </p>
        ) : null}
      </div>
    </Drawer>
  );
}
