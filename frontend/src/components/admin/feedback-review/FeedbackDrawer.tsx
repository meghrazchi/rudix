"use client";

import { useState, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ItemPicker } from "@/components/admin/access/ItemPicker";
import {
  REVIEW_STATUSES,
  SEVERITIES,
  currentStatus,
} from "@/components/admin/feedback-review/feedback-values";
import { FactList, type Fact } from "@/components/admin/insights/FactList";
import { useCategoryLabel } from "@/components/admin/insights/use-category-label";
import { useFigures } from "@/components/admin/insights/use-figures";
import { usePeople } from "@/components/admin/insights/use-people";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Select, Textarea } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  redactFeedbackDiagnostics,
  updateFeedbackReviewItem,
  type FeedbackReviewItemResponse,
  type UpdateReviewItemPayload,
} from "@/lib/api/feedback-review";
import { queryKeys } from "@/lib/api/query";

/** One rating: what was asked and answered, what to do, and its status. */
export function FeedbackDrawer({
  item,
  onClose,
  onUpdated,
  onConvert,
  onSaveAnswer,
}: {
  item: FeedbackReviewItemResponse;
  onClose: () => void;
  onUpdated: (item: FeedbackReviewItemResponse) => void;
  onConvert: () => void;
  onSaveAnswer: () => void;
}) {
  const t = useTranslations("adminFeedbackReview");
  const queryClient = useQueryClient();
  const { people } = usePeople();
  const [redacting, setRedacting] = useState(false);
  const [form, setForm] = useState({
    status: currentStatus(item.status) as string,
    severity: item.severity as string,
    reviewer_notes: item.reviewer_notes ?? "",
    reviewer_id: item.reviewer_id ?? "",
    linked_eval_question_id: item.linked_eval_question_id ?? "",
    linked_document_id: item.linked_document_id ?? "",
  });
  const [linked, setLinked] = useState<PickerOption | null>(
    item.linked_document_id
      ? { id: item.linked_document_id, name: item.linked_document_id }
      : null,
  );
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: queryKeys.feedbackReview.all });
  const save = useMutation({
    mutationFn: () =>
      updateFeedbackReviewItem(
        item.review_id,
        Object.fromEntries(
          Object.entries(form).map(([key, value]) => [
            key,
            value.trim() || null,
          ]),
        ) as UpdateReviewItemPayload,
      ),
    onSuccess: () => {
      void refresh();
      onClose();
    },
  });
  const { feedback } = item;
  const redact = useMutation({
    mutationFn: (feedbackId: string) => redactFeedbackDiagnostics(feedbackId),
    onSuccess: (updated) => {
      void refresh();
      onUpdated(updated);
    },
    onSettled: () => setRedacting(false),
  });
  const error = save.error ?? redact.error;
  const bind = (key: keyof typeof form) => ({
    value: form[key],
    onChange: (event: { target: { value: string } }) =>
      setForm({ ...form, [key]: event.target.value }),
  });

  return (
    <Drawer
      open
      onClose={onClose}
      title={t("detail.title")}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            variant="primary"
            loading={save.isPending}
            onClick={() => save.mutate()}
          >
            {t("actions.save")}
          </Button>
        </>
      }
    >
      <div className="space-y-6">
        <Exchange item={item} />
        <Facts item={item} />
        <div className="flex flex-wrap gap-2">
          {feedback?.converted_to_eval_question_id ? null : (
            <Button size="sm" onClick={onConvert}>
              {t("actions.convertToEval")}
            </Button>
          )}
          <Button size="sm" onClick={onSaveAnswer}>
            {t("actions.saveKnowledgeCard")}
          </Button>
          {feedback && !feedback.redacted_at ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setRedacting(true)}
            >
              {t("actions.redactDiagnostics")}
            </Button>
          ) : null}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("fields.status")}>
            <Select {...bind("status")}>
              {REVIEW_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {t(`statuses.${status}`)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("fields.severity")}>
            <Select {...bind("severity")}>
              {SEVERITIES.map((severity) => (
                <option key={severity} value={severity}>
                  {t(`severities.${severity}`)}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <Field label={t("fields.assignee")}>
          <Select {...bind("reviewer_id")}>
            <option value="">{t("detail.nobody")}</option>
            {people
              .concat(
                form.reviewer_id &&
                  !people.some(({ id }) => id === form.reviewer_id)
                  ? { id: form.reviewer_id, name: form.reviewer_id }
                  : [],
              )
              .map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
          </Select>
        </Field>
        <Field label={t("fields.reviewerNotes")}>
          <Textarea rows={3} maxLength={4000} {...bind("reviewer_notes")} />
        </Field>
        <details>
          <summary className="app-focus text-app-ink cursor-pointer rounded text-sm font-medium">
            {t("detail.links")}
          </summary>
          <div className="mt-4 space-y-4">
            <ItemPicker
              kind="document"
              label={t("fields.document")}
              value={linked}
              onSelect={(document) => {
                setLinked(document);
                setForm({ ...form, linked_document_id: document?.id ?? "" });
              }}
            />
          </div>
        </details>
        {error ? (
          <p role="alert" className="text-app-danger text-sm">
            {getApiErrorMessage(error)}
          </p>
        ) : null}
      </div>
      {redacting && feedback ? (
        <ConfirmDialog
          open
          title={t("detail.redactTitle")}
          description={t("detail.redactHint")}
          confirmLabel={t("actions.redactDiagnostics")}
          pending={redact.isPending}
          onConfirm={() => redact.mutate(feedback.feedback_id)}
          onClose={() => setRedacting(false)}
        />
      ) : null}
    </Drawer>
  );
}

function Passage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <h3 className="text-app-ink-muted text-sm">{title}</h3>
      <p dir="auto" className="text-app-ink mt-1 text-base whitespace-pre-wrap">
        {children}
      </p>
    </div>
  );
}

function Exchange({ item }: { item: FeedbackReviewItemResponse }) {
  const t = useTranslations("adminFeedbackReview.detail");
  const { feedback, message } = item;
  const question = feedback?.question_text;
  const answer = feedback?.answer_text ?? message?.content_preview;
  if (feedback?.redacted_at) {
    return (
      <p className="text-app-ink-muted text-sm">{t("diagnosticsRedacted")}</p>
    );
  }
  return (
    <>
      {question ? <Passage title={t("question")}>{question}</Passage> : null}
      {answer ? <Passage title={t("answer")}>{answer}</Passage> : null}
      {feedback?.comment ? (
        <Passage title={t("comment")}>{feedback.comment}</Passage>
      ) : null}
    </>
  );
}

function Facts({ item }: { item: FeedbackReviewItemResponse }) {
  const t = useTranslations("adminFeedbackReview.fields");
  const ratings = useTranslations("adminFeedbackReview.ratings");
  const reasons = useTranslations("chat.feedback.reasons");
  const categoryLabel = useCategoryLabel();
  const figures = useFigures();
  const { nameOf } = usePeople();
  const { feedback, message } = item;
  const confidence = feedback?.confidence_score ?? message?.confidence_score;
  const facts: (Fact | null)[] = [
    feedback
      ? {
          label: t("rating"),
          value: ratings(feedback.rating === "up" ? "up" : "down"),
        }
      : null,
    feedback
      ? { label: t("by"), value: nameOf(feedback.submitter_user_id) }
      : null,
    {
      label: t("created"),
      value: figures.day(
        (feedback?.submitted_at ?? item.created_at).slice(0, 10),
      ),
    },
    feedback?.category
      ? { label: t("category"), value: categoryLabel(feedback.category) }
      : null,
    feedback?.reason
      ? {
          label: t("reason"),
          value: reasons.has(feedback.reason)
            ? reasons(feedback.reason)
            : feedback.reason,
        }
      : null,
    confidence == null
      ? null
      : { label: t("confidence"), value: figures.percent(confidence) },
    feedback?.citations
      ? {
          label: t("citations"),
          value: figures.number(feedback.citations.length),
        }
      : null,
    {
      label: t("model"),
      value: feedback?.model_name ?? message?.model_name ?? null,
    },
    feedback?.llm_provider
      ? { label: t("provider"), value: feedback.llm_provider }
      : null,
    message?.latency_ms == null
      ? null
      : {
          label: t("time"),
          value: figures.seconds(message.latency_ms),
        },
    feedback?.trace_id ? { label: t("trace"), value: feedback.trace_id } : null,
    item.resolved_at
      ? {
          label: t("resolved"),
          value: figures.day(item.resolved_at.slice(0, 10)),
        }
      : null,
  ];
  return <FactList inDrawer facts={facts.filter((fact) => fact !== null)} />;
}
