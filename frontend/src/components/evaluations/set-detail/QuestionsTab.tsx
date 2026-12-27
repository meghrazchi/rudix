"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { RowMenu } from "@/components/admin/kit/RowMenu";
import { SetHealth } from "@/components/evaluations/set-detail/SetHealth";
import { LEVELS } from "@/components/evaluations/set-detail/question-form";
import { useQuestions } from "@/components/evaluations/set-detail/use-questions";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { PagedTable } from "@/components/evaluations/shared/PagedTable";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import {
  deleteEvaluationQuestion,
  type EvaluationQuestionResponse,
} from "@/lib/api/evaluations";

const QuestionDrawer = dynamic(
  () =>
    import("@/components/evaluations/set-detail/QuestionDrawer").then(
      (module) => module.QuestionDrawer,
    ),
  { ssr: false },
);
const ImportDialog = dynamic(
  () =>
    import("@/components/evaluations/set-detail/ImportDialog").then(
      (module) => module.ImportDialog,
    ),
  { ssr: false },
);
const FeedbackDialog = dynamic(
  () =>
    import("@/components/evaluations/set-detail/FeedbackDialog").then(
      (module) => module.FeedbackDialog,
    ),
  { ssr: false },
);

type Question = EvaluationQuestionResponse;
type Open =
  | { kind: "edit"; question?: Question }
  | { kind: "delete"; question: Question }
  | { kind: "import" }
  | { kind: "feedback" };

export function QuestionsTab({
  setId,
  setName,
}: {
  setId: string;
  setName: string;
}) {
  const t = useTranslations("evaluations.questions");
  const client = useQueryClient();
  const errorText = useErrorText();
  const { canManage, canEdit } = useEvaluationAccess();
  const { read, write } = useUrlState();
  const [search, setSearch] = useState(read("q") ?? "");
  const [open, setOpen] = useState<Open | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const questions = useQuestions(setId);
  const level = read("level");
  const remove = useMutation({
    mutationFn: (question: Question) =>
      deleteEvaluationQuestion(setId, question.evaluation_question_id),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["evaluations"] });
      setOpen(null);
    },
  });

  const words = search.trim().toLowerCase();
  const rows = (questions.data ?? []).filter(
    (question) =>
      (!level || question.difficulty === level) &&
      [
        question.question,
        question.expected_answer ?? "",
        ...(question.tags ?? []),
      ]
        .join(" ")
        .toLowerCase()
        .includes(words),
  );
  const columns: TableColumn<Question>[] = [
    {
      id: "question",
      header: t("question"),
      sortValue: (row) => row.question,
      cell: (row) => <bdi className="line-clamp-3">{row.question}</bdi>,
    },
    {
      id: "answer",
      header: t("answer"),
      cell: (row) =>
        row.expected_answer ? (
          <bdi className="line-clamp-3">{row.expected_answer}</bdi>
        ) : (
          t("noAnswer")
        ),
    },
    {
      id: "difficulty",
      header: t("difficulty"),
      hideOnPhone: true,
      cell: (row) => {
        const known = LEVELS.find((value) => value === row.difficulty);
        return known ? t(`levels.${known}`) : "-";
      },
    },
    {
      id: "tags",
      header: t("tags"),
      hideOnPhone: true,
      cell: (row) => (row.tags?.length ? row.tags.join(", ") : "-"),
    },
  ];
  const close = () => setOpen(null);
  const actions = canEdit ? (
    <>
      <Button onClick={() => setOpen({ kind: "edit" })}>{t("add")}</Button>
      <RowMenu
        name={setName}
        actions={[
          { label: t("import"), onSelect: () => setOpen({ kind: "import" }) },
          ...(canManage
            ? [
                {
                  label: t("fromFeedback"),
                  onSelect: () => setOpen({ kind: "feedback" }),
                },
              ]
            : []),
        ]}
      />
    </>
  ) : null;

  return (
    <div className="space-y-6">
      {result ? (
        <Notice tone="success" onDismiss={() => setResult(null)}>
          {result}
        </Notice>
      ) : null}
      <PagedTable
        label={t("title")}
        columns={columns}
        rows={rows}
        rowId={(row) => row.evaluation_question_id}
        rowLabel={(row) => row.question}
        onRowOpen={
          canEdit
            ? (question) => setOpen({ kind: "edit", question })
            : undefined
        }
        rowActions={
          canEdit
            ? (question) => [
                {
                  label: t("remove"),
                  danger: true,
                  onSelect: () => {
                    remove.reset();
                    setOpen({ kind: "delete", question });
                  },
                },
              ]
            : undefined
        }
        search={{
          value: search,
          placeholder: t("search"),
          onChange: (value) => {
            setSearch(value);
            write({ q: value, page: null });
          },
        }}
        filters={[
          {
            id: "level",
            label: t("difficulty"),
            value: level,
            onChange: (value) => write({ level: value, page: null }),
            options: LEVELS.map((value) => ({
              value,
              label: t(`levels.${value}`),
            })),
          },
        ]}
        toolbarActions={actions}
        isLoading={questions.isLoading}
        error={questions.error}
        onRetry={() => void questions.refetch()}
        emptyTitle={t("emptyTitle")}
        emptyDescription={canEdit ? t("emptyHint") : undefined}
      />
      {questions.data?.length ? <SetHealth setId={setId} /> : null}
      {open?.kind === "edit" ? (
        <QuestionDrawer
          setId={setId}
          question={open.question}
          onClose={close}
        />
      ) : null}
      {open?.kind === "import" ? (
        <ImportDialog setId={setId} onClose={close} />
      ) : null}
      {open?.kind === "feedback" ? (
        <FeedbackDialog
          setId={setId}
          onClose={close}
          onAdded={(text) => {
            setResult(text);
            close();
          }}
        />
      ) : null}
      {open?.kind === "delete" ? (
        <ConfirmDialog
          open
          title={t("removeTitle")}
          description={<bdi>{open.question.question}</bdi>}
          confirmLabel={t("remove")}
          pending={remove.isPending}
          error={errorText(remove.error)}
          onClose={close}
          onConfirm={() => remove.mutate(open.question)}
        />
      ) : null}
    </div>
  );
}
