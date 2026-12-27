"use client";

import { useId } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import {
  createEvaluationSet,
  updateEvaluationSet,
  type EvaluationSetResponse,
} from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";

const schema = z.object({
  name: z.string().trim().min(1, "required").max(255, "tooLong"),
  description: z.string().trim().max(8000, "tooLong"),
});

type SetForm = z.infer<typeof schema>;

/** Creates a set, or changes the name and description of `set`. */
export function SetFormDialog({
  set,
  onClose,
  onSaved,
}: {
  set?: EvaluationSetResponse;
  onClose: () => void;
  onSaved: (setId: string) => void;
}) {
  const t = useTranslations("evaluations.setForm");
  const ui = useTranslations("ui");
  const formId = useId();
  const client = useQueryClient();
  const errorText = useErrorText();
  const form = useForm<SetForm>({
    resolver: zodResolver(schema),
    defaultValues: {
      name: set?.name ?? "",
      description: set?.description ?? "",
    },
  });
  const save = useMutation({
    mutationFn: ({ name, description }: SetForm) => {
      const payload = { name, description: description || null };
      return set
        ? updateEvaluationSet(set.evaluation_set_id, payload)
        : createEvaluationSet(payload);
    },
    onSuccess: async (saved) => {
      await client.invalidateQueries({ queryKey: queryKeys.evaluations.sets });
      onSaved(saved.evaluation_set_id);
    },
  });
  const message = (name: keyof SetForm) => {
    const key = form.formState.errors[name]?.message;
    return key ? t(`invalid.${key}`) : undefined;
  };
  return (
    <Dialog
      open
      onClose={onClose}
      title={set ? t("editTitle") : t("newTitle")}
      description={set ? undefined : t("newHint")}
      footer={
        <>
          <Button onClick={onClose}>{ui("cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={save.isPending}
          >
            {set ? t("save") : t("create")}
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
        <Field label={t("name")} error={message("name")}>
          <Input data-overlay-autofocus="true" {...form.register("name")} />
        </Field>
        <Field label={t("description")} error={message("description")}>
          <Textarea rows={3} {...form.register("description")} />
        </Field>
        {save.error ? (
          <p role="alert" className="text-app-danger">
            {errorText(save.error)}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
