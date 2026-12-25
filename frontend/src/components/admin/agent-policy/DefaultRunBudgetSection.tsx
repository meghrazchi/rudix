"use client";

import { useTranslations } from "next-intl";

import type { DefaultRunBudget } from "@/lib/api/admin-agent-policy";

export function DefaultRunBudgetSection({
  budget,
}: {
  budget: DefaultRunBudget;
}) {
  const t = useTranslations("agentWorkspace.policy");
  const items: Array<[string, string]> = [
    [t("runtimeMode"), budget.runtime_mode],
    [t("maxSteps"), String(budget.max_steps)],
    [t("maxToolCalls"), String(budget.max_tool_calls_per_run)],
    [t("maxTokens"), String(budget.max_total_tokens)],
    [t("maxCost"), String(budget.max_total_cost_usd)],
    [t("specMax"), String(budget.tool_spec_max_tokens)],
  ];
  return (
    <section
      aria-label={t("defaultsTitle")}
      className="border-app-border bg-app-surface rounded-lg border p-5"
    >
      <h2 className="text-app-ink text-lg font-semibold">
        {t("defaultsTitle")}
      </h2>
      <p className="text-app-ink-muted mt-1 text-sm">{t("defaultsBody")}</p>
      <dl className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {items.map(([label, value]) => (
          <div key={label} className="border-app-border rounded-lg border p-3">
            <dt className="text-app-ink-muted text-[13px] font-semibold">
              {label}
            </dt>
            <dd className="text-app-ink mt-1 text-xl font-semibold">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
