"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Dialog } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { convertFeedbackToCases } from "@/lib/api/evaluations";
import { listFeedbackReviewItems } from "@/lib/api/feedback-review";

const LIMIT = 50;

/** Turns questions that people rated as badly answered into test questions. */
export function FeedbackDialog({
  setId,
  onClose,
  onAdded,
}: {
  setId: string;
  onClose: () => void;
  onAdded: (result: string) => void;
}) {
  const t = useTranslations("evaluations.feedback");
  const ui = useTranslations("ui");
  const client = useQueryClient();
  const errorText = useErrorText();
  const [chosen, setChosen] = useState<readonly string[]>([]);
  const feedback = useQuery({
    queryKey: ["evaluations", "bad-feedback"],
    queryFn: () =>
      listFeedbackReviewItems({ rating: "down", limit: LIMIT, offset: 0 }),
  });
  const rated = (feedback.data?.items ?? []).flatMap(({ feedback: item }) =>
    item?.question_text && !item.converted_to_eval_question_id
      ? [{ ...item, question: item.question_text }]
      : [],
  );
  const add = useMutation({
    mutationFn: () =>
      convertFeedbackToCases({
        evaluation_set_id: setId,
        feedback_ids: [...chosen],
      }),
    onSuccess: async (result) => {
      await client.invalidateQueries({ queryKey: ["evaluations"] });
      onAdded(
        `${t("added", { count: result.created })}${
          result.skipped ? ` ${t("skipped", { count: result.skipped })}` : ""
        }`,
      );
    },
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title")}
      description={t("description")}
      footer={
        <>
          <Button onClick={onClose}>{ui("cancel")}</Button>
          <Button
            variant="primary"
            loading={add.isPending}
            disabled={chosen.length === 0}
            onClick={() => add.mutate()}
          >
            {chosen.length ? t("addCount", { count: chosen.length }) : t("add")}
          </Button>
        </>
      }
    >
      <SectionState
        isLoading={feedback.isLoading}
        error={feedback.error}
        onRetry={() => void feedback.refetch()}
        isEmpty={rated.length === 0}
        emptyTitle={t("none")}
      >
        <div className="space-y-3">
          {rated.map((item) => (
            <Checkbox
              key={item.feedback_id}
              label={item.question}
              description={item.comment ?? undefined}
              checked={chosen.includes(item.feedback_id)}
              onChange={(event) =>
                setChosen(
                  event.target.checked
                    ? [...chosen, item.feedback_id]
                    : chosen.filter((id) => id !== item.feedback_id),
                )
              }
            />
          ))}
          {(feedback.data?.total ?? 0) > LIMIT ? (
            <p className="text-app-ink-subtle">
              {t("newest", { count: LIMIT })}
            </p>
          ) : null}
        </div>
      </SectionState>
      {add.error ? (
        <p role="alert" className="text-app-danger mt-4">
          {errorText(add.error)}
        </p>
      ) : null}
    </Dialog>
  );
}
