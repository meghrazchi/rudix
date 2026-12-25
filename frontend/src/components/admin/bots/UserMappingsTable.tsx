"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { EmptyState } from "@/components/states/EmptyState";
import { LoadingState } from "@/components/states/LoadingState";
import { listBotUserMappings, upsertBotUserMapping } from "@/lib/api/bots";
import { queryKeys } from "@/lib/api/query";
import { getTeamCapabilities, listTeamMembers } from "@/lib/api/team";

import { AdminQueryError } from "./AdminQueryError";
import {
  CARD_CLASS,
  CARD_TITLE_CLASS,
  INPUT_CLASS,
  LABEL_CLASS,
  PRIMARY_BUTTON_CLASS,
} from "./styles";

export const userMappingSchema = z.object({
  external_user_id: z.string().trim().min(1).max(255),
  rudix_user_id: z.string().trim().uuid(),
  external_email: z.union([z.literal(""), z.string().trim().email().max(255)]),
});

type UserMappingValues = z.infer<typeof userMappingSchema>;

const EMPTY: UserMappingValues = {
  external_user_id: "",
  rudix_user_id: "",
  external_email: "",
};

export function UserMappingsTable({
  installationId,
}: {
  installationId: string;
}) {
  const t = useTranslations("adminBots.mappings");
  const queryClient = useQueryClient();
  const mappingsKey = queryKeys.adminBots.mappings(installationId);
  const mappingsQuery = useQuery({
    queryKey: mappingsKey,
    queryFn: () => listBotUserMappings(installationId),
  });
  const membersEnabled = getTeamCapabilities().listMembersEnabled;
  const membersQuery = useQuery({
    queryKey: queryKeys.teamMemberPicker("bot-mappings", ""),
    queryFn: () => listTeamMembers({ limit: 100 }),
    enabled: membersEnabled,
  });
  const members = (membersQuery.data?.items ?? []).filter(
    (member): member is typeof member & { user_id: string } =>
      Boolean(member.user_id),
  );
  const nameFor = (userId: string) =>
    members.find((member) => member.user_id === userId)?.name ?? userId;

  const form = useForm<UserMappingValues>({
    resolver: zodResolver(userMappingSchema),
    defaultValues: EMPTY,
  });
  const mutation = useMutation({
    mutationFn: (values: UserMappingValues) =>
      upsertBotUserMapping(installationId, {
        external_user_id: values.external_user_id,
        rudix_user_id: values.rudix_user_id,
        external_email: values.external_email || null,
        status: "active",
      }),
    onSuccess: async () => {
      form.reset(EMPTY);
      await queryClient.invalidateQueries({ queryKey: mappingsKey });
    },
  });
  const { errors } = form.formState;
  const items = mappingsQuery.data?.items ?? [];

  return (
    <section className={CARD_CLASS} aria-labelledby="bot-mappings-title">
      <h2 id="bot-mappings-title" className={CARD_TITLE_CLASS}>
        {t("title")}
      </h2>
      <p className="text-app-ink-muted mb-4 text-sm">{t("description")}</p>
      {mappingsQuery.isLoading ? (
        <LoadingState compact title={t("loading")} />
      ) : mappingsQuery.isError ? (
        <AdminQueryError
          error={mappingsQuery.error}
          onRetry={() => void mappingsQuery.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState compact title={t("emptyTitle")} />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-start text-sm">
            <thead className="text-app-ink-muted text-[13px]">
              <tr>
                <th className="py-2 pe-4">{t("externalUser")}</th>
                <th className="py-2 pe-4">{t("rudixUser")}</th>
                <th className="py-2 pe-4">{t("status")}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((mapping) => (
                <tr key={mapping.id} className="border-app-border border-t">
                  <td className="py-2 pe-4">{mapping.external_user_id}</td>
                  <td className="py-2 pe-4">
                    {nameFor(mapping.rudix_user_id)}
                  </td>
                  <td className="py-2 pe-4">
                    {t(`statuses.${mapping.status}`)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <form
        noValidate
        aria-label={t("formLabel")}
        className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-4 sm:items-end"
        onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
      >
        <label className={LABEL_CLASS}>
          {t("externalUser")}
          <input
            className={INPUT_CLASS}
            {...form.register("external_user_id")}
          />
        </label>
        <label className={LABEL_CLASS}>
          {t("rudixUser")}
          {membersEnabled && members.length > 0 ? (
            <select className={INPUT_CLASS} {...form.register("rudix_user_id")}>
              <option value="">{t("chooseMember")}</option>
              {members.map((member) => (
                <option key={member.user_id} value={member.user_id}>
                  {member.name} ({member.email})
                </option>
              ))}
            </select>
          ) : (
            <input
              className={INPUT_CLASS}
              placeholder={t("rudixUserIdPlaceholder")}
              {...form.register("rudix_user_id")}
            />
          )}
        </label>
        <label className={LABEL_CLASS}>
          {t("externalEmail")}
          <input
            type="email"
            className={INPUT_CLASS}
            {...form.register("external_email")}
          />
        </label>
        <button
          type="submit"
          className={PRIMARY_BUTTON_CLASS}
          disabled={mutation.isPending}
        >
          {mutation.isPending ? t("saving") : t("save")}
        </button>
        {errors.external_user_id ||
        errors.rudix_user_id ||
        errors.external_email ? (
          <p role="alert" className="text-app-danger text-sm sm:col-span-4">
            {t("invalid")}
          </p>
        ) : null}
      </form>
      {mutation.isError ? (
        <div className="mt-3">
          <AdminQueryError
            error={mutation.error}
            onRetry={() => mutation.reset()}
          />
        </div>
      ) : null}
    </section>
  );
}
