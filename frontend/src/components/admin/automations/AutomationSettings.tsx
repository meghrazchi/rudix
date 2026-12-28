"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { BudgetForm } from "@/components/admin/automations/BudgetForm";
import type { AutomationSettingsState } from "@/components/admin/automations/use-admin-automations";
import { useFigures } from "@/components/admin/insights/use-figures";
import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import { StatTile } from "@/components/ui/StatTile";
import { Switch } from "@/components/ui/Switch";

/** Numbers of the month, the switches and the budget. */
export function AutomationSettings({
  state,
}: {
  state: AutomationSettingsState;
}) {
  const t = useTranslations("adminAutomations");
  const errorText = useErrorText();
  const { money, number } = useFigures();
  const [asking, setAsking] = useState(false);
  const { data: settings, update } = state;
  const budget = settings?.monthly_budget_usd ?? 0;
  const used = settings?.used_this_month_usd ?? 0;
  return (
    <SectionState
      isLoading={state.isLoading}
      error={state.error}
      onRetry={() => void state.refetch()}
    >
      {settings ? (
        <div className="space-y-8">
          {settings.switch === "paused_by_operator" ? (
            <Notice tone="warning">{t("operator")}</Notice>
          ) : used >= budget ? (
            <Notice tone="warning">{t("reached")}</Notice>
          ) : null}
          <div className="grid gap-4 sm:grid-cols-2">
            <StatTile
              label={t("results")}
              value={
                settings.results_this_month > 0
                  ? number(settings.results_this_month)
                  : null
              }
              emptyHint={t("resultsHint")}
            />
            <StatTile
              label={t("cost")}
              value={money(used)}
              note={t("costNote", { budget: money(budget) })}
            />
          </div>
          <Section title={t("settings")}>
            <div className="max-w-2xl space-y-6">
              <Switch
                label={t("enabled")}
                description={t("enabledHint")}
                checked={settings.enabled}
                disabled={update.isPending}
                onCheckedChange={(enabled) =>
                  enabled ? update.mutate({ enabled }) : setAsking(true)
                }
              />
              <Switch
                label={t("email")}
                description={t("emailHint")}
                checked={settings.email_allowed}
                disabled={update.isPending}
                onCheckedChange={(allowed) =>
                  update.mutate({ email_allowed: allowed })
                }
              />
              <BudgetForm settings={settings} update={update} />
              {update.error ? (
                <Notice tone="danger">{errorText(update.error)}</Notice>
              ) : update.isSuccess ? (
                <Notice tone="success">{t("saved")}</Notice>
              ) : null}
            </div>
          </Section>
          <ConfirmDialog
            open={asking}
            title={t("turnOffTitle")}
            description={t("turnOffHint")}
            confirmLabel={t("turnOff")}
            onClose={() => setAsking(false)}
            onConfirm={() => {
              setAsking(false);
              update.mutate({ enabled: false });
            }}
          />
        </div>
      ) : null}
    </SectionState>
  );
}
