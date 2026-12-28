"use client";

import { useState, type FormEvent } from "react";
import { useTranslations } from "next-intl";

import { NumberField, readNumber } from "@/components/admin/kit/NumberField";
import type { AutomationSettingsState } from "@/components/admin/automations/use-admin-automations";
import { Button } from "@/components/ui/Button";
import type { AdminAutomationSettings } from "@/lib/api/automations";

const RANGE = { min: 0, max: 1_000_000, step: 0.01 };

/** What automations of the organization may cost in a month. */
export function BudgetForm({
  settings,
  update,
}: {
  settings: AdminAutomationSettings;
  update: AutomationSettingsState["update"];
}) {
  const t = useTranslations("adminAutomations");
  const [text, setText] = useState(String(settings.monthly_budget_usd));
  const value = readNumber(text, RANGE);
  const isDirty = value !== settings.monthly_budget_usd;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (typeof value !== "number" || !isDirty) return;
    update.mutate({ monthly_budget_usd: value });
  }

  return (
    <form noValidate onSubmit={submit} className="max-w-sm space-y-3">
      <NumberField
        {...RANGE}
        required
        label={t("budget")}
        hint={t(settings.budget_is_default ? "budgetDefault" : "budgetHint")}
        value={text}
        onChange={setText}
      />
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          variant="primary"
          loading={update.isPending}
          disabled={typeof value !== "number" || !isDirty}
        >
          {t("save")}
        </Button>
        {settings.budget_is_default ? null : (
          <Button
            disabled={update.isPending}
            onClick={() =>
              update.mutate(
                { use_default_budget: true },
                {
                  onSuccess: (saved) =>
                    setText(String(saved.monthly_budget_usd)),
                },
              )
            }
          >
            {t("useDefault")}
          </Button>
        )}
      </div>
    </form>
  );
}
