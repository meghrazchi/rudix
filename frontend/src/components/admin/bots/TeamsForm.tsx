"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { createBotInstallation, updateBotCredential } from "@/lib/api/bots";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

/** Connects the Teams bot. The password goes to the server and nowhere else. */
export function TeamsForm({ onClose }: { onClose: () => void }) {
  const t = useTranslations("adminBots.teams");
  const queryClient = useQueryClient();
  const [values, setValues] = useState({ id: "", tenant: "", name: "" });
  const [secret, setSecret] = useState("");
  const mutation = useMutation({
    gcTime: 0,
    mutationFn: async () => {
      const token = secret.trim();
      const installation = await createBotInstallation({
        provider: "teams",
        external_workspace_id: values.id.trim(),
        external_tenant_id: values.tenant.trim() || null,
        display_name: values.name.trim() || null,
        status: "enabled",
      });
      await updateBotCredential(installation.id, {
        bot_token: token,
        scopes: [],
      });
    },
    onSuccess: onClose,
    onSettled: () => {
      setSecret("");
      // Also after an error: the bot may exist already without its password.
      void queryClient.invalidateQueries({
        queryKey: queryKeys.adminBots.installations,
      });
    },
  });
  const field = (name: keyof typeof values, required = false) => (
    <Field label={t(name)} hint={t(`${name}Hint`)} required={required}>
      <Input
        dir={name === "name" ? undefined : "ltr"}
        autoComplete="off"
        maxLength={255}
        value={values[name]}
        onChange={(event) =>
          setValues((current) => ({ ...current, [name]: event.target.value }))
        }
      />
    </Field>
  );
  return (
    <FormDrawer
      title={t("title")}
      submitLabel={t("submit")}
      canSubmit={values.id.trim() !== "" && secret.trim() !== ""}
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={() => mutation.mutate()}
      onClose={onClose}
    >
      {field("id", true)}
      <Field label={t("secret")} hint={t("secretHint")} required>
        <Input
          type="password"
          dir="ltr"
          autoComplete="new-password"
          spellCheck={false}
          maxLength={4096}
          value={secret}
          onChange={(event) => setSecret(event.target.value)}
        />
      </Field>
      {field("tenant")}
      {field("name")}
    </FormDrawer>
  );
}
