"use client";

import { useState } from "react";
import {
  Archive,
  Copy,
  History,
  MoreHorizontal,
  RotateCcw,
} from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { MenuItem } from "@/components/documents/MenuItem";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { Popover } from "@/components/ui/Popover";
import { answerAccess } from "@/components/verified-answers/verified-answers-format";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  approveVerifiedAnswer,
  archiveVerifiedAnswer,
  deprecateVerifiedAnswer,
  duplicateVerifiedAnswer,
  publishVerifiedAnswer,
  rejectVerifiedAnswer,
  restoreVerifiedAnswer,
  submitForReview,
  type VerifiedAnswerResponse,
} from "@/lib/api/verified-answers";
import { usePermissions } from "@/lib/use-permissions";

/** Each step takes the answer id; only rejecting needs a note. */
const STEPS = {
  submit: (id: string) => submitForReview(id),
  approve: (id: string) => approveVerifiedAnswer(id),
  reject: (id: string, note: string) => rejectVerifiedAnswer(id, note),
  publish: (id: string) => publishVerifiedAnswer(id),
  deprecate: (id: string) => deprecateVerifiedAnswer(id),
  restore: (id: string) => restoreVerifiedAnswer(id),
  archive: (id: string) => archiveVerifiedAnswer(id),
  duplicate: (id: string) => duplicateVerifiedAnswer(id),
};

type Step = keyof typeof STEPS;
type AskedStep = "deprecate" | "restore" | "archive";

function RejectDialog({
  isPending,
  onReject,
  onClose,
}: {
  isPending: boolean;
  onReject: (note: string) => void;
  onClose: () => void;
}) {
  const t = useTranslations("verifiedAnswers");
  const [note, setNote] = useState("");
  return (
    <Dialog
      open
      title={t("confirm.rejectTitle")}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            variant="danger"
            disabled={!note.trim() || isPending}
            onClick={() => onReject(note)}
          >
            {t("confirm.rejectConfirm")}
          </Button>
        </>
      }
    >
      <Field required label={t("confirm.rejectReason")}>
        <Textarea
          data-overlay-autofocus="true"
          rows={3}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
      </Field>
    </Dialog>
  );
}

/** The next step as buttons, everything else in a menu; by role and status. */
export function KnowledgeCardActions({
  answer,
  queryKey,
  onDuplicated,
}: {
  answer: VerifiedAnswerResponse;
  queryKey: unknown[];
  onDuplicated?: (newAnswerId: string) => void;
}) {
  const t = useTranslations("verifiedAnswers");
  const queryClient = useQueryClient();
  const { role } = usePermissions();
  const [asked, setAsked] = useState<AskedStep | null>(null);
  const [isRejecting, setIsRejecting] = useState(false);

  const { isAdmin, isReviewer, isWriter } = answerAccess(role);
  const { status } = answer;
  const isRestorable = status === "archived" || status === "deprecated";

  const mutation = useMutation({
    mutationFn: async ({ step, note = "" }: { step: Step; note?: string }) =>
      STEPS[step](answer.answer_id, note),
    onSuccess: (result, { step }) => {
      setIsRejecting(false);
      void queryClient.invalidateQueries({ queryKey });
      if (step === "duplicate" && result) onDuplicated?.(result.answer_id);
    },
  });
  const isPending = mutation.isPending;
  const run = (step: Step) => mutation.mutate({ step });

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {status === "draft" && isWriter ? (
          <Button size="sm" disabled={isPending} onClick={() => run("submit")}>
            {t("actions.submit")}
          </Button>
        ) : null}
        {status === "pending_review" && isReviewer ? (
          <>
            <Button
              size="sm"
              disabled={isPending}
              onClick={() => run("approve")}
            >
              {t("actions.approve")}
            </Button>
            <Button
              size="sm"
              disabled={isPending}
              onClick={() => setIsRejecting(true)}
            >
              {t("actions.reject")}
            </Button>
          </>
        ) : null}
        {status === "approved" && isAdmin ? (
          <Button size="sm" disabled={isPending} onClick={() => run("publish")}>
            {t("actions.publish")}
          </Button>
        ) : null}
        {isWriter ? (
          <div className="ms-auto">
            <Popover
              floating
              size="sm"
              label={t("actions.more", { title: answer.title })}
              icon={<MoreHorizontal aria-hidden="true" className="h-4 w-4" />}
            >
              {(close) => {
                const ask = (step: AskedStep) => () => {
                  close();
                  setAsked(step);
                };
                return (
                  <div className="w-52 p-1">
                    <MenuItem
                      icon={<Copy aria-hidden="true" />}
                      label={t("actions.duplicate")}
                      disabled={isPending}
                      onClick={() => {
                        close();
                        run("duplicate");
                      }}
                    />
                    {isAdmin && status === "published" ? (
                      <MenuItem
                        icon={<History aria-hidden="true" />}
                        label={t("actions.deprecate")}
                        disabled={isPending}
                        onClick={ask("deprecate")}
                      />
                    ) : null}
                    {isAdmin && isRestorable ? (
                      <MenuItem
                        icon={<RotateCcw aria-hidden="true" />}
                        label={t("actions.restore")}
                        disabled={isPending}
                        onClick={ask("restore")}
                      />
                    ) : null}
                    {isAdmin && !isRestorable ? (
                      <MenuItem
                        danger
                        icon={<Archive aria-hidden="true" />}
                        label={t("actions.archive")}
                        disabled={isPending}
                        onClick={ask("archive")}
                      />
                    ) : null}
                  </div>
                );
              }}
            </Popover>
          </div>
        ) : null}
      </div>
      {mutation.error ? (
        <p className="text-app-danger text-sm" role="alert">
          {getApiErrorMessage(mutation.error)}
        </p>
      ) : null}
      {isRejecting ? (
        <RejectDialog
          isPending={isPending}
          onReject={(note) => mutation.mutate({ step: "reject", note })}
          onClose={() => setIsRejecting(false)}
        />
      ) : null}
      {asked ? (
        <ConfirmDialog
          open
          destructive={asked !== "restore"}
          title={t(`actions.${asked}`)}
          description={t(`confirm.${asked}`)}
          confirmLabel={t(`actions.${asked}`)}
          onClose={() => setAsked(null)}
          onConfirm={() => {
            setAsked(null);
            run(asked);
          }}
        />
      ) : null}
    </div>
  );
}
