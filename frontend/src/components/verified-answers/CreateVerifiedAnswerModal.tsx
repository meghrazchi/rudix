"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createVerifiedAnswer,
  createVerifiedAnswerFromFeedback,
  createVerifiedAnswerFromMessage,
  type CitationIn,
  type CreateVerifiedAnswerRequest,
} from "@/lib/api/verified-answers";

type ManualMode = {
  kind: "manual";
};

type FromMessageMode = {
  kind: "from-message";
  messageId: string;
  prefillAnswerText?: string;
  prefillCitations?: CitationIn[];
};

type FromFeedbackMode = {
  kind: "from-feedback";
  reviewId: string;
};

type Props = {
  mode: ManualMode | FromMessageMode | FromFeedbackMode;
  onClose: () => void;
  onCreated?: (answerId: string) => void;
  invalidateKey?: unknown[];
};

const TITLE_KEYS = {
  manual: "titleManual",
  "from-message": "titleMessage",
  "from-feedback": "titleFeedback",
} as const;

/** Form for a new answer: written by hand, or from a chat answer. */
export function CreateVerifiedAnswerModal({
  mode,
  onClose,
  onCreated,
  invalidateKey,
}: Props) {
  const t = useTranslations("verifiedAnswers.create");
  const tAll = useTranslations("verifiedAnswers");
  const qc = useQueryClient();

  const [title, setTitle] = useState("");
  const [question, setQuestion] = useState("");
  const [answerText, setAnswerText] = useState(
    mode.kind === "from-message" ? (mode.prefillAnswerText ?? "") : "",
  );
  const isFromExternal =
    mode.kind === "from-message" || mode.kind === "from-feedback";
  const [tags, setTags] = useState("");
  const [reviewDate, setReviewDate] = useState("");
  const [expiryDate, setExpiryDate] = useState("");

  const mutation = useMutation({
    mutationFn: async () => {
      if (mode.kind === "from-message") {
        return createVerifiedAnswerFromMessage(mode.messageId, {
          title: title.trim(),
          question: question.trim() || undefined,
          tags: tags.trim() || undefined,
          review_date: reviewDate || undefined,
          expiry_date: expiryDate || undefined,
        });
      }

      if (mode.kind === "from-feedback") {
        return createVerifiedAnswerFromFeedback(mode.reviewId, {
          title: title.trim(),
          question: question.trim() || undefined,
          tags: tags.trim() || undefined,
          review_date: reviewDate || undefined,
          expiry_date: expiryDate || undefined,
        });
      }

      const payload: CreateVerifiedAnswerRequest = {
        title: title.trim(),
        question: question.trim(),
        answer_text: answerText.trim(),
        tags: tags.trim() || undefined,
        review_date: reviewDate || undefined,
        expiry_date: expiryDate || undefined,
      };
      return createVerifiedAnswer(payload);
    },
    onSuccess: (result) => {
      if (invalidateKey) {
        qc.invalidateQueries({ queryKey: invalidateKey });
      }
      onCreated?.(result.answer_id);
      onClose();
    },
  });

  const canSubmit =
    title.trim().length > 0 &&
    (isFromExternal ||
      (question.trim().length > 0 && answerText.trim().length > 0));

  return (
    <Dialog
      open
      title={t(TITLE_KEYS[mode.kind])}
      description={
        mode.kind === "from-message"
          ? t("noteMessage")
          : mode.kind === "from-feedback"
            ? t("noteFeedback")
            : undefined
      }
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{tAll("actions.cancel")}</Button>
          <Button
            variant="primary"
            onClick={() => mutation.mutate()}
            disabled={!canSubmit || mutation.isPending}
          >
            {mutation.isPending ? t("submitting") : t("submit")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field required label={t("title")}>
          <Input
            data-overlay-autofocus="true"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={512}
          />
        </Field>
        {isFromExternal ? (
          <Field label={t("questionOptional")} hint={t("questionOptionalHint")}>
            <Input
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              maxLength={2000}
            />
          </Field>
        ) : (
          <>
            <Field required label={t("question")} hint={t("questionHint")}>
              <Input
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                maxLength={2000}
              />
            </Field>
            <Field required label={t("answer")}>
              <Textarea
                value={answerText}
                onChange={(e) => setAnswerText(e.target.value)}
                rows={6}
              />
            </Field>
          </>
        )}
        <Field label={t("tags")} hint={t("tagsHint")}>
          <Input value={tags} onChange={(e) => setTags(e.target.value)} />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("reviewDate")}>
            <Input
              type="date"
              value={reviewDate}
              onChange={(e) => setReviewDate(e.target.value)}
            />
          </Field>
          <Field label={t("expiryDate")}>
            <Input
              type="date"
              value={expiryDate}
              onChange={(e) => setExpiryDate(e.target.value)}
            />
          </Field>
        </div>
        {mutation.error ? (
          <p className="text-app-danger" role="alert">
            {getApiErrorMessage(mutation.error)}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}
