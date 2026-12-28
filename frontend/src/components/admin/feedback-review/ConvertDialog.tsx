"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select, Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import { listEvaluationSets } from "@/lib/api/evaluations";
import {
  convertFeedbackToEvalCase,
  type ConvertToEvalCasePayload,
} from "@/lib/api/feedback-review";
import { queryKeys } from "@/lib/api/query";

const LEVELS = ["easy", "medium", "hard"] as const;

/** Adds the rated question to a set of test questions. */
export function ConvertDialog({
  reviewId,
  onClose,
  onConverted,
}: {
  reviewId: string;
  onClose: () => void;
  onConverted: () => void;
}) {
  const t = useTranslations("adminFeedbackReview");
  const [set, setSet] = useState("");
  const [difficulty, setDifficulty] = useState<string>("medium");
  const [notes, setNotes] = useState("");
  const sets = useQuery({
    queryKey: queryKeys.evaluationSetsList,
    queryFn: () => listEvaluationSets({ limit: 100, offset: 0 }),
  });
  const convert = useMutation({
    mutationFn: () =>
      convertFeedbackToEvalCase(reviewId, {
        evaluation_set_id: set,
        default_difficulty:
          difficulty as ConvertToEvalCasePayload["default_difficulty"],
        reviewer_notes: notes.trim() || null,
      }),
    onSuccess: onConverted,
  });
  const error = sets.error ?? convert.error;

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("convert.title")}
      description={t("convert.hint")}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            variant="primary"
            disabled={!set}
            loading={convert.isPending}
            onClick={() => convert.mutate()}
          >
            {t("convert.submit")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("convert.dataset")}>
          <Select value={set} onChange={(event) => setSet(event.target.value)}>
            <option value="">
              {sets.isPending
                ? t("convert.loadingDatasets")
                : t("convert.selectDataset")}
            </option>
            {sets.data?.items.map((item) => (
              <option
                key={item.evaluation_set_id}
                value={item.evaluation_set_id}
              >
                {item.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("convert.difficulty")}>
          <Select
            value={difficulty}
            onChange={(event) => setDifficulty(event.target.value)}
          >
            {LEVELS.map((level) => (
              <option key={level} value={level}>
                {t(`difficulty.${level}`)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("convert.reviewerNotesOptional")}>
          <Textarea
            rows={2}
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
    </Dialog>
  );
}
