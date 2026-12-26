"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import dynamic from "next/dynamic";
import { useForm } from "react-hook-form";

import {
  Card,
  Field,
  INPUT,
  MutationError,
  PRIMARY_BUTTON,
  QueryView,
} from "@/components/protect/ui";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import {
  getProtectSettings,
  updateProtectSettings,
} from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import type { ProtectSettings } from "@/lib/schemas/ai-security";
import {
  protectSettingsFormSchema,
  type ProtectSettingsFormValues,
} from "@/lib/schemas/protect-forms";
import { useEffectivePermissions } from "@/lib/use-permissions";

// Below the form, so it loads apart from the page (bundle budget).
const ScopeLabelsSection = dynamic(
  () =>
    import("@/components/protect/ScopeLabelsSection").then(
      (m) => m.ScopeLabelsSection,
    ),
  { ssr: false, loading: () => <SkeletonBlock rows={4} /> },
);

const daysOrNull = (value: string) => (value === "" ? null : Number(value));

function SettingsForm({
  settings,
  canManage,
}: {
  settings: ProtectSettings;
  canManage: boolean;
}) {
  const t = useTranslations("protect.settings");
  const common = useTranslations("common");
  const queryClient = useQueryClient();
  const form = useForm<ProtectSettingsFormValues>({
    resolver: zodResolver(protectSettingsFormSchema),
    defaultValues: {
      event_retention_days: settings.event_retention_is_default
        ? ""
        : String(settings.event_retention_days),
      issue_retention_days: settings.issue_retention_is_default
        ? ""
        : String(settings.issue_retention_days),
      show_monitoring_notice: settings.show_monitoring_notice,
    },
  });
  const { errors } = form.formState;
  const save = useMutation({
    mutationFn: (values: ProtectSettingsFormValues) =>
      updateProtectSettings({
        event_retention_days: daysOrNull(values.event_retention_days),
        issue_retention_days: daysOrNull(values.issue_retention_days),
        show_monitoring_notice: values.show_monitoring_notice,
      }),
    onSuccess: (saved) => {
      queryClient.setQueryData(protectKeys.settings, saved);
      return queryClient.invalidateQueries({
        queryKey: protectKeys.notice,
      });
    },
  });
  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={form.handleSubmit((values) => save.mutate(values))}
    >
      <p className="text-sm">
        {settings.monitoring_enabled ? t("monitoringOn") : t("monitoringOff")}
      </p>
      <fieldset disabled={!canManage} className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          {(["event_retention_days", "issue_retention_days"] as const).map(
            (name) => (
              <Field
                key={name}
                label={t(name)}
                hint={
                  settings[
                    name === "event_retention_days"
                      ? "event_retention_is_default"
                      : "issue_retention_is_default"
                  ]
                    ? t("defaultDays", { count: settings[name] })
                    : t("emptyForDefault")
                }
                error={errors[name]?.message}
              >
                {(control) => (
                  <input
                    {...control}
                    {...form.register(name)}
                    inputMode="numeric"
                    className={INPUT}
                  />
                )}
              </Field>
            ),
          )}
        </div>
        <div>
          <label className="flex items-center gap-2 text-sm font-semibold">
            <input
              type="checkbox"
              {...form.register("show_monitoring_notice")}
            />
            {t("showNotice")}
          </label>
          <p className="text-app-ink-muted text-xs">{t("showNoticeHint")}</p>
        </div>
      </fieldset>
      {canManage ? (
        <div className="flex items-center gap-3">
          <button
            type="submit"
            className={PRIMARY_BUTTON}
            disabled={save.isPending}
          >
            {common("save")}
          </button>
          <span role="status" className="text-app-success text-sm">
            {save.isSuccess ? t("saved") : ""}
          </span>
        </div>
      ) : null}
      <MutationError error={save.error} />
    </form>
  );
}

export function ProtectSettingsPage() {
  const t = useTranslations("protect.settings");
  const { hasPermission } = useEffectivePermissions();
  const canManage = hasPermission("ai_security:manage");
  const query = useQuery({
    queryKey: protectKeys.settings,
    queryFn: getProtectSettings,
  });
  return (
    <div className="space-y-6">
      <Card title={t("title")} description={t("description")}>
        <QueryView query={query}>
          {(settings) => (
            <SettingsForm settings={settings} canManage={canManage} />
          )}
        </QueryView>
      </Card>
      <ScopeLabelsSection canManage={canManage} />
    </div>
  );
}
