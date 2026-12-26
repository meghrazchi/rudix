"use client";

import { useId } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import { changePassword } from "@/lib/api/profile";

const MIN_LENGTH = 8;
const MAX_LENGTH = 128;

type PasswordValues = { current: string; next: string; repeat: string };

export function PasswordDialog({
  onClose,
  onChanged,
}: {
  onClose: () => void;
  onChanged: () => void;
}) {
  const t = useTranslations("settings.profile.password");
  const tUi = useTranslations("ui");
  const formId = useId();
  const { register, handleSubmit, formState } = useForm<PasswordValues>();
  const { errors } = formState;
  const change = useMutation({
    mutationFn: ({ current, next, repeat }: PasswordValues) =>
      changePassword(current, next, repeat),
    onSuccess: onChanged,
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("change")}
      description={t("effect")}
      footer={
        <>
          <Button onClick={onClose}>{tUi("cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={change.isPending}
          >
            {t("change")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        noValidate
        className="space-y-4"
        onSubmit={handleSubmit((values) => change.mutate(values))}
      >
        <Field label={t("current")} error={errors.current?.message}>
          <Input
            type="password"
            autoComplete="current-password"
            data-overlay-autofocus="true"
            {...register("current", { required: t("currentRequired") })}
          />
        </Field>
        <Field
          label={t("new")}
          hint={t("rule", { min: MIN_LENGTH })}
          error={errors.next?.message}
        >
          <Input
            type="password"
            autoComplete="new-password"
            {...register("next", {
              validate: (value) =>
                value.length < MIN_LENGTH
                  ? t("tooShort", { min: MIN_LENGTH })
                  : value.length <= MAX_LENGTH ||
                    t("tooLong", { max: MAX_LENGTH }),
            })}
          />
        </Field>
        <Field label={t("repeat")} error={errors.repeat?.message}>
          <Input
            type="password"
            autoComplete="new-password"
            {...register("repeat", {
              validate: (value, values) =>
                value === values.next || t("mismatch"),
            })}
          />
        </Field>
        {change.isError ? (
          <p role="alert" className="text-app-danger">
            {getApiErrorMessage(change.error)}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
