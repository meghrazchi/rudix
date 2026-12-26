"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import {
  useGovernance,
  useSaveGovernance,
} from "@/components/admin/governance/use-governance";
import { FormFooter } from "@/components/admin/kit/FormFooter";
import { NotAppliedNotice } from "@/components/admin/kit/Notice";
import { NumberField, readNumber } from "@/components/admin/kit/NumberField";
import { SectionState } from "@/components/ui/SectionState";
import type {
  GovernanceBudgetConfig,
  GovernancePolicyResponse,
} from "@/lib/api/admin-governance";

type Rule = { min: number; max: number; step?: number; optional?: boolean };

/** Same limits as the server; `optional` fields may stay empty (no limit). */
const FIELDS = {
  max_steps: { min: 1, max: 200 },
  max_tool_calls_per_run: { min: 1, max: 500 },
  max_total_cost_usd: { min: 0, max: 1_000_000, step: 0.01, optional: true },
  max_total_tokens: { min: 1, max: 50_000_000, optional: true },
  max_tool_timeout_ms: { min: 100, max: 300_000 },
  max_tool_retry_attempts: { min: 0, max: 10 },
  max_tool_input_bytes: { min: 512, max: 10_000_000 },
  max_tool_output_bytes: { min: 512, max: 10_000_000 },
} as const satisfies Record<keyof GovernanceBudgetConfig, Rule>;
type Name = keyof typeof FIELDS;
const NAMES = Object.keys(FIELDS) as Name[];

/** What one run of an agent may use at most. */
export function BudgetForm() {
  const query = useGovernance();
  return (
    <SectionState
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
    >
      {query.data ? <Limits data={query.data} /> : null}
    </SectionState>
  );
}

function Limits({ data }: { data: GovernancePolicyResponse }) {
  const t = useTranslations("adminAgents");
  const [changes, setChanges] = useState<Partial<Record<Name, string>>>({});
  const mutation = useSaveGovernance(() => setChanges({}));
  const textOf = (name: Name) =>
    changes[name] ?? String(data.policy.budgets[name] ?? "");
  const numbers = NAMES.map((name) => {
    const rule: Rule = FIELDS[name];
    const value = readNumber(textOf(name), rule);
    return [
      name,
      value,
      value === undefined || (value === null && !rule.optional),
    ] as const;
  });
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        mutation.mutate({
          budgets: Object.fromEntries(
            numbers.map(([name, value]) => [name, value]),
          ) as Record<Name, number>,
        });
      }}
      className="max-w-[880px] space-y-6"
    >
      <NotAppliedNotice />
      <div className="grid gap-5 sm:grid-cols-2">
        {NAMES.map((name) => {
          const { optional, ...range }: Rule = FIELDS[name];
          return (
            <NumberField
              key={name}
              label={t(`budgets.${name}`)}
              hint={optional ? t("budgets.optional") : undefined}
              required={!optional}
              value={textOf(name)}
              onChange={(value) => {
                mutation.reset();
                setChanges((current) => ({ ...current, [name]: value }));
              }}
              {...range}
            />
          );
        })}
      </div>
      <FormFooter
        isDirty={Object.keys(changes).length > 0}
        canSave={numbers.every(([, , wrong]) => !wrong)}
        pending={mutation.isPending}
        error={mutation.error}
        saved={mutation.isSuccess}
        updatedAt={data.policy_updated_at}
        onDiscard={() => setChanges({})}
      />
    </form>
  );
}
