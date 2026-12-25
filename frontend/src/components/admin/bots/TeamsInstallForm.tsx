"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { createBotInstallation, updateBotCredential } from "@/lib/api/bots";
import { queryKeys } from "@/lib/api/query";

import { AdminQueryError } from "./AdminQueryError";
import {
  HELP_TEXT_CLASS,
  INPUT_CLASS,
  LABEL_CLASS,
  PRIMARY_BUTTON_CLASS,
} from "./styles";

export const teamsInstallSchema = z.object({
  external_workspace_id: z.string().trim().min(1).max(255),
  external_tenant_id: z.string().trim().max(255),
  display_name: z.string().trim().max(255),
  bot_token: z.string().trim().min(1).max(4096),
});

export type TeamsInstallValues = z.infer<typeof teamsInstallSchema>;

const EMPTY: TeamsInstallValues = {
  external_workspace_id: "",
  external_tenant_id: "",
  display_name: "",
  bot_token: "",
};

export function TeamsInstallForm({
  onInstalled,
}: {
  onInstalled?: (installationId: string) => void;
}) {
  const t = useTranslations("adminBots.teams");
  const queryClient = useQueryClient();
  const form = useForm<TeamsInstallValues>({
    resolver: zodResolver(teamsInstallSchema),
    defaultValues: EMPTY,
  });

  const mutation = useMutation({
    mutationFn: async (values: TeamsInstallValues) => {
      const installation = await createBotInstallation({
        provider: "teams",
        external_workspace_id: values.external_workspace_id,
        external_tenant_id: values.external_tenant_id || null,
        display_name: values.display_name || null,
        status: "enabled",
      });
      await updateBotCredential(installation.id, {
        bot_token: values.bot_token,
        scopes: [],
      });
      return installation;
    },
    onSuccess: async (installation) => {
      // The credential is write-only: clear it from the form at once.
      form.reset(EMPTY);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminBots.installations,
      });
      onInstalled?.(installation.id);
    },
    onError: () => {
      form.setValue("bot_token", "");
    },
  });

  const { errors } = form.formState;

  return (
    <form
      noValidate
      aria-label={t("formLabel")}
      className="space-y-3"
      onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <label className={LABEL_CLASS}>
          {t("workspaceId")}
          <input
            className={INPUT_CLASS}
            autoComplete="off"
            {...form.register("external_workspace_id")}
          />
          {errors.external_workspace_id ? (
            <span className="text-app-danger text-[13px]">{t("required")}</span>
          ) : null}
        </label>
        <label className={LABEL_CLASS}>
          {t("tenantId")}
          <input
            className={INPUT_CLASS}
            autoComplete="off"
            {...form.register("external_tenant_id")}
          />
        </label>
        <label className={LABEL_CLASS}>
          {t("displayName")}
          <input
            className={INPUT_CLASS}
            autoComplete="off"
            {...form.register("display_name")}
          />
        </label>
      </div>
      <label className={LABEL_CLASS}>
        {t("credential")}
        <input
          type="password"
          className={INPUT_CLASS}
          autoComplete="new-password"
          spellCheck={false}
          {...form.register("bot_token")}
        />
        <span className={HELP_TEXT_CLASS}>{t("credentialHelp")}</span>
        {errors.bot_token ? (
          <span className="text-app-danger block text-[13px]">
            {t("required")}
          </span>
        ) : null}
      </label>
      <button
        type="submit"
        className={PRIMARY_BUTTON_CLASS}
        disabled={mutation.isPending}
      >
        {mutation.isPending ? t("saving") : t("submit")}
      </button>
      {mutation.isSuccess ? (
        <p role="status" className="text-app-success text-sm">
          {t("saved")}
        </p>
      ) : null}
      {mutation.isError ? (
        <AdminQueryError
          error={mutation.error}
          onRetry={() => mutation.reset()}
        />
      ) : null}
    </form>
  );
}
