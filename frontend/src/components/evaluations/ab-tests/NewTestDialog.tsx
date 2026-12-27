"use client";

import { useId } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { createAbExperiment } from "@/lib/api/ab-testing";

const schema = z.object({
  name: z.string().trim().min(1, "required").max(255, "tooLong"),
  setId: z.string().min(1, "required"),
  description: z.string().trim().max(4000, "tooLong"),
});

type TestForm = z.infer<typeof schema>;

export function NewTestDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (experimentId: string) => void;
}) {
  const t = useTranslations("evaluations.abTests");
  const ui = useTranslations("ui");
  const formId = useId();
  const client = useQueryClient();
  const errorText = useErrorText();
  const sets = useQuestionSets();
  const form = useForm<TestForm>({
    resolver: zodResolver(schema),
    defaultValues: { name: "", setId: "", description: "" },
  });
  const create = useMutation({
    mutationFn: (values: TestForm) =>
      createAbExperiment({
        name: values.name,
        evaluation_set_id: values.setId,
        ...(values.description ? { description: values.description } : {}),
      }),
    onSuccess: async (test) => {
      await client.invalidateQueries({ queryKey: ["evaluations", "ab-tests"] });
      onCreated(test.experiment_id);
    },
  });
  const message = (name: keyof TestForm) => {
    const key = form.formState.errors[name]?.message;
    return key ? t(`invalid.${key}`) : undefined;
  };
  const failure = errorText(create.error ?? sets.error);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("new")}
      description={t("newHint")}
      footer={
        <>
          <Button onClick={onClose}>{ui("cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={create.isPending}
          >
            {t("create")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        noValidate
        className="space-y-5"
        onSubmit={form.handleSubmit((values) => create.mutate(values))}
      >
        <Field label={t("name")} error={message("name")}>
          <Input data-overlay-autofocus="true" {...form.register("name")} />
        </Field>
        <Field label={t("set")} error={message("setId")}>
          <Select {...form.register("setId")}>
            <option value="">{t("chooseSet")}</option>
            {sets.data?.items.map((set) => (
              <option key={set.evaluation_set_id} value={set.evaluation_set_id}>
                {set.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label={t("about")}
          hint={t("optional")}
          error={message("description")}
        >
          <Textarea rows={2} {...form.register("description")} />
        </Field>
        {failure ? (
          <p role="alert" className="text-app-danger">
            {failure}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
