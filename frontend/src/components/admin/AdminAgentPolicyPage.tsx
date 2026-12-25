"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AgentTools } from "@/components/admin/agent-policy/AgentTools";
import { BudgetForm } from "@/components/admin/agent-policy/BudgetForm";
import { TabPage } from "@/components/admin/kit/AdminPage";
import { Disclosure, Facts, Section } from "@/components/admin/kit/Section";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import {
  getAgentPolicy,
  type DefaultRunBudget,
} from "@/lib/api/admin-agent-policy";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const DEFAULTS = [
  "max_steps",
  "max_tool_calls_per_run",
  "max_total_tokens",
  "max_total_cost_usd",
  "tool_spec_max_tokens",
] as const satisfies readonly (keyof DefaultRunBudget)[];

/** What agents may spend and how each of their tools may be used. */
export function AdminAgentPolicyPage() {
  const { state } = useAuthSession();
  return canViewAdminUsage(state.session?.role) ? (
    <Budgets />
  ) : (
    <ForbiddenState />
  );
}

function Budgets() {
  const t = useTranslations("adminAgents");
  const query = useQuery({
    queryKey: queryKeys.admin.agentPolicy,
    queryFn: getAgentPolicy,
    staleTime: 30_000,
  });
  const defaults = query.data?.default_run_budget;
  return (
    <TabPage>
      <Section title={t("budgets.title")} description={t("budgets.explain")}>
        <BudgetForm />
      </Section>
      <Section title={t("toolsTitle")} description={t("toolsText")}>
        <AgentTools
          policy={query.data}
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      </Section>
      {defaults ? (
        <Disclosure label={t("defaults.title")}>
          <p className="text-app-ink-muted mb-4 max-w-2xl text-sm">
            {t("defaults.explain")}
          </p>
          <Facts
            columns={3}
            items={[
              {
                label: t("defaults.mode"),
                value: t(`defaults.${defaults.runtime_mode}`),
              },
              ...DEFAULTS.map((name) => ({
                label: t(
                  name === "tool_spec_max_tokens"
                    ? "defaults.toolSize"
                    : `budgets.${name}`,
                ),
                value: defaults[name].toLocaleString(),
              })),
            ]}
          />
        </Disclosure>
      ) : null}
    </TabPage>
  );
}
