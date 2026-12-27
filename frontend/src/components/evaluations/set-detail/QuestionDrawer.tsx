"use client";

import { useId, type ReactNode } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { Controller, useForm } from "react-hook-form";

import {
  BEHAVIORS,
  LANGUAGES,
  LEVELS,
  questionDefaults,
  questionSchema,
  toQuestion,
  toQuestionUpdate,
  type QuestionForm,
} from "@/components/evaluations/set-detail/question-form";
import { DocumentPicker } from "@/components/evaluations/shared/DocumentPicker";
import { LazyDisclosure } from "@/components/evaluations/shared/LazyDisclosure";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { getDocument } from "@/lib/api/documents";
import {
  createEvaluationQuestion,
  updateEvaluationQuestion,
  type EvaluationQuestionResponse,
} from "@/lib/api/evaluations";

type Props = {
  setId: string;
  /** Left out for a new question. */
  question?: EvaluationQuestionResponse;
  onClose: () => void;
};

/** Adds or changes one question. The document is shown by its name. */
export function QuestionDrawer(props: Props) {
  const t = useTranslations("evaluations.question");
  const documentId = props.question?.expected_document_id;
  const document = useQuery({
    queryKey: ["documents", "evaluation-question", documentId],
    queryFn: () => getDocument(documentId as string),
    enabled: Boolean(documentId),
    retry: false,
  });
  if (document.isLoading) {
    return (
      <Drawer open title={t("editTitle")} onClose={props.onClose}>
        <SkeletonBlock rows={5} />
      </Drawer>
    );
  }
  return (
    <QuestionFormDrawer
      {...props}
      documentName={document.data?.filename ?? t("documentUnknown")}
    />
  );
}

function QuestionFormDrawer({
  setId,
  question,
  documentName,
  onClose,
}: Props & { documentName: string }) {
  const t = useTranslations("evaluations.question");
  const ui = useTranslations("ui");
  const formId = useId();
  const client = useQueryClient();
  const errorText = useErrorText();
  const form = useForm<QuestionForm>({
    resolver: zodResolver(questionSchema),
    defaultValues: questionDefaults(question, documentName),
  });
  const save = useMutation({
    mutationFn: (values: QuestionForm) =>
      question
        ? updateEvaluationQuestion(
            setId,
            question.evaluation_question_id,
            toQuestionUpdate(values),
          )
        : createEvaluationQuestion(setId, toQuestion(values)),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["evaluations"] });
      onClose();
    },
  });
  const message = (name: keyof QuestionForm) => {
    const key = form.formState.errors[name]?.message;
    return key ? t(`invalid.${key}`) : undefined;
  };
  const select = (
    name:
      | "behavior"
      | "difficulty"
      | "questionLanguage"
      | "answerLanguage"
      | "sourceLanguage",
    options: readonly string[],
    text: (option: string) => string,
    hint?: ReactNode,
  ) => {
    // The server changes these values, but cannot remove one.
    const removable = !form.formState.defaultValues?.[name];
    return (
      <Field label={t(name)} hint={hint}>
        <Select {...form.register(name)}>
          {removable ? <option value="">{t("notSet")}</option> : null}
          {options.map((option) => (
            <option key={option} value={option}>
              {text(option)}
            </option>
          ))}
        </Select>
      </Field>
    );
  };
  const languageName = (code: string) => t(`languages.${code}`);

  return (
    <Drawer
      open
      onClose={onClose}
      title={question ? t("editTitle") : t("newTitle")}
      footer={
        <>
          <Button onClick={onClose}>{ui("cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={save.isPending}
          >
            {question ? t("save") : t("add")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        noValidate
        className="space-y-5"
        onSubmit={form.handleSubmit((values) => save.mutate(values))}
      >
        <Field label={t("question")} error={message("question")}>
          <Textarea
            rows={3}
            dir="auto"
            data-overlay-autofocus="true"
            {...form.register("question")}
          />
        </Field>
        <Field
          label={t("answer")}
          hint={t("answerHint")}
          error={message("answer")}
        >
          <Textarea rows={4} dir="auto" {...form.register("answer")} />
        </Field>
        <Controller
          control={form.control}
          name="document"
          render={({ field }) => (
            <DocumentPicker
              label={t("document")}
              hint={t("documentHint")}
              max={1}
              value={field.value}
              onChange={field.onChange}
            />
          )}
        />
        <Field label={t("page")} error={message("page")}>
          <Input inputMode="numeric" dir="ltr" {...form.register("page")} />
        </Field>
        <LazyDisclosure label={t("more")}>
          <div className="space-y-5">
            {select(
              "behavior",
              BEHAVIORS,
              (value) => t(`behaviors.${value}`),
              t("behaviorHint"),
            )}
            {select("difficulty", LEVELS, (value) => t(`levels.${value}`))}
            <Field
              label={t("tags")}
              hint={t("tagsHint")}
              error={message("tags")}
            >
              <Input {...form.register("tags")} />
            </Field>
            {select("questionLanguage", LANGUAGES, languageName)}
            {select("answerLanguage", LANGUAGES, languageName)}
            {select("sourceLanguage", LANGUAGES, languageName)}
          </div>
        </LazyDisclosure>
        {save.error ? (
          <p role="alert" className="text-app-danger">
            {errorText(save.error)}
          </p>
        ) : null}
      </form>
    </Drawer>
  );
}
