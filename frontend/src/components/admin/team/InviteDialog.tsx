"use client";

import { useId, useMemo, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslations } from "next-intl";

import { INVITE_ROLES, roleKey } from "@/components/admin/team/teamShared";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { inviteTeamMember } from "@/lib/api/team";

const inviteSchema = z.object({
  email: z.string().trim().min(1).email(),
  name: z.string().trim().max(255).optional(),
  role: z.enum(INVITE_ROLES),
});
type InviteValues = z.infer<typeof inviteSchema>;

export function InviteDialog({
  onClose,
  onSuccess,
}: {
  onClose: () => void;
  onSuccess: () => void;
}) {
  const t = useTranslations("adminTeam");
  const formId = useId();
  const localizedInviteSchema = useMemo(
    () =>
      inviteSchema.extend({
        email: z
          .string()
          .trim()
          .min(1, t("validation.emailRequired"))
          .email(t("validation.emailInvalid")),
      }),
    [t],
  );
  const form = useForm<InviteValues>({
    resolver: zodResolver(localizedInviteSchema),
    defaultValues: { email: "", name: "", role: "member" },
  });
  const [apiError, setApiError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: inviteTeamMember,
    onSuccess: () => onSuccess(),
    onError: (err) =>
      setApiError(
        isApiClientError(err) && err.code === "already_member"
          ? t("errors.alreadyMember")
          : getApiErrorMessage(err),
      ),
  });

  function handleSubmit(values: InviteValues) {
    setApiError(null);
    const trimmedName = values.name?.trim();
    mutation.mutate({
      email: values.email.trim().toLowerCase(),
      role: values.role,
      ...(trimmedName ? { name: trimmedName } : {}),
    });
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("inviteDialog.title")}
      description={t("inviteDialog.description")}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={mutation.isPending}
          >
            {mutation.isPending
              ? t("actions.sending")
              : t("actions.sendInvite")}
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
          label={t("inviteDialog.emailLabel")}
          error={form.formState.errors.email?.message}
        >
          <Input
            type="email"
            data-overlay-autofocus="true"
            placeholder={t("inviteDialog.emailPlaceholder")}
            {...form.register("email")}
          />
        </Field>
        <Field label={`${t("inviteDialog.nameLabel")} ${t("optional")}`}>
          <Input
            placeholder={t("inviteDialog.namePlaceholder")}
            autoComplete="name"
            {...form.register("name")}
          />
        </Field>
        <Field label={t("inviteDialog.roleLabel")}>
          <Select {...form.register("role")}>
            {INVITE_ROLES.map((role) => (
              <option key={role} value={role}>
                {t(roleKey(role))}
              </option>
            ))}
          </Select>
        </Field>
        {apiError ? (
          <p role="alert" className="text-app-danger">
            {apiError}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
