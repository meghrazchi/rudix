"use client";

import { useId, useMemo, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Eye, EyeOff } from "lucide-react";
import { z } from "zod";
import { useTranslations } from "next-intl";

import {
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
} from "@/components/account/password-schema";
import { teamErrorText } from "@/components/admin/team/teamShared";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { classifyAccountError } from "@/lib/api/auth-account";
import { setMemberPassword, type TeamMember } from "@/lib/api/team";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";

export type SetPasswordValues = { password: string; confirm: string };

export function SetPasswordDialog({
  member,
  onClose,
  onSuccess,
}: {
  member: TeamMember;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const t = useTranslations("adminTeam");
  const violationText = useTranslations("authAccount.violations");
  const { runWithStepUp } = useStepUp();
  const formId = useId();
  const localizedPasswordSchema = useMemo(
    () =>
      z
        .object({
          password: z
            .string()
            .min(PASSWORD_MIN_LENGTH, t("validation.passwordLength"))
            .max(PASSWORD_MAX_LENGTH, violationText("too_long")),
          confirm: z.string(),
        })
        .refine((value) => value.password === value.confirm, {
          message: t("validation.passwordMismatch"),
          path: ["confirm"],
        }),
    [t, violationText],
  );
  const form = useForm<SetPasswordValues>({
    resolver: zodResolver(localizedPasswordSchema),
    defaultValues: { password: "", confirm: "" },
  });
  const { errors } = form.formState;
  const [apiError, setApiError] = useState<string | null>(null);
  const [showPassword, setShowPassword] = useState(false);
  const fieldType = showPassword ? "text" : "password";
  const EyeIcon = showPassword ? EyeOff : Eye;

  const mutation = useMutation({
    mutationFn: (password: string) =>
      runWithStepUp(() => setMemberPassword(member.member_id, password)),
    onSuccess: () => onSuccess(),
    onError: (err) => {
      if (isStepUpCancelledError(err)) return;
      const { violations } = classifyAccountError(err);
      setApiError(
        violations.length > 0
          ? violations.map((code) => violationText(code)).join(" ")
          : teamErrorText(t, err),
      );
    },
  });

  function handleSubmit(values: SetPasswordValues) {
    setApiError(null);
    mutation.mutate(values.password);
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("password.dialogLabel")}
      description={member.name || member.email}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={mutation.isPending}
          >
            {mutation.isPending ? t("actions.saving") : t("password.title")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        onSubmit={form.handleSubmit(handleSubmit)}
        noValidate
        className="space-y-4"
      >
        <Field
          label={t("password.newPassword")}
          error={errors.password?.message}
        >
          <Input
            type={fieldType}
            data-overlay-autofocus="true"
            placeholder={t("password.minCharacters")}
            autoComplete="new-password"
            {...form.register("password")}
          />
        </Field>
        <div className="flex items-end gap-2">
          <div className="flex-1">
            <Field
              label={t("password.confirm")}
              error={errors.confirm?.message}
            >
              <Input
                type={fieldType}
                placeholder={t("password.repeat")}
                autoComplete="new-password"
                {...form.register("confirm")}
              />
            </Field>
          </div>
          <IconButton
            label={showPassword ? t("password.hide") : t("password.show")}
            icon={<EyeIcon aria-hidden="true" className="h-4 w-4" />}
            onClick={() => setShowPassword((shown) => !shown)}
          />
        </div>
        {apiError ? (
          <p role="alert" className="text-app-danger">
            {apiError}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
