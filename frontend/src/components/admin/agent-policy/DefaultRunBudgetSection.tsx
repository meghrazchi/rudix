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
      className="rounded-2xl border border-[#d7d4e8] bg-white p-5 shadow-sm"
    >
      <h2 className="text-lg font-bold text-[#2a2640]">{t("defaultsTitle")}</h2>
      <p className="mt-1 text-sm text-[#6a6780]">{t("defaultsBody")}</p>
      <dl className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {items.map(([label, value]) => (
          <div key={label} className="rounded-xl border border-[#ece9f5] p-3">
            <dt className="text-xs font-semibold tracking-wide text-[#6a6780] uppercase">
              {label}
            </dt>
            <dd className="mt-1 text-xl font-bold text-[#2a2640]">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
