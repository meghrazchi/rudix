"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import {
  risksOf,
  toRequest,
  toRules,
  type AgentRules,
} from "@/components/admin/governance/agent-rules";
import { useSaveGovernance } from "@/components/admin/governance/use-governance";
import { FormFooter } from "@/components/admin/kit/FormFooter";
import { NotAppliedNotice, Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { Checkbox } from "@/components/ui/Checkbox";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import type { GovernancePolicyResponse } from "@/lib/api/admin-governance";
import { getApiErrorMessage } from "@/lib/api/errors";

type Flag = {
  [Key in keyof AgentRules]: AgentRules[Key] extends boolean ? Key : never;
}[keyof AgentRules];

/** What agents may do, with which tools, and where their models run. */
export function AgentRulesForm({ data }: { data: GovernancePolicyResponse }) {
  const t = useTranslations("adminAgents.approvals");
  const [draft, setDraft] = useState<AgentRules | null>(null);
  const [asking, setAsking] = useState(false);
  const mutation = useSaveGovernance(() => {
    setDraft(null);
    setAsking(false);
  });
  const rules = draft ?? toRules(data);
  const risks = risksOf(data, rules);
  const set = (change: Partial<AgentRules>) => {
    mutation.reset();
    setDraft({ ...rules, ...change });
  };
  const save = () => mutation.mutate(toRequest(data, rules));
  const flag = (name: Flag) => (
    <Checkbox
      label={t(`${name}.label`)}
      description={t(`${name}.hint`)}
      checked={rules[name]}
      onChange={(event) => set({ [name]: event.target.checked })}
    />
  );
  const toolGroup = (effect: "read_only" | "side_effect") => {
    const tools = data.tool_catalog.filter(
      (tool) =>
        (tool.effect_policy === "side_effect") === (effect === "side_effect"),
    );
    const blocked = effect === "side_effect" && !rules.changes;
    if (tools.length === 0) return null;
    return (
      <fieldset disabled={blocked}>
        <legend className="text-app-ink text-sm font-medium">
          {t(`${effect}.title`)}
        </legend>
        <p className="text-app-ink-subtle mt-1 text-sm">
          {t(blocked ? "side_effect.blocked" : `${effect}.hint`)}
        </p>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          {tools.map((tool) => (
            <Checkbox
              key={tool.name}
              label={tool.name}
              description={tool.capability}
              checked={!blocked && rules.tools.includes(tool.name)}
              onChange={(event) =>
                set({
                  tools: event.target.checked
                    ? [...rules.tools, tool.name]
                    : rules.tools.filter((name) => name !== tool.name),
                })
              }
            />
          ))}
        </div>
      </fieldset>
    );
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (risks.length > 0) setAsking(true);
        else save();
      }}
      className="space-y-8"
    >
      <Section title={t("agentsTitle")}>
        <div className="space-y-4">
          <NotAppliedNotice />
          {flag("agents")}
          {flag("changes")}
        </div>
      </Section>
      <Section title={t("toolsTitle")} description={t("toolsText")}>
        {data.tool_catalog.length === 0 ? (
          <p className="text-app-ink-subtle text-sm">{t("noTools")}</p>
        ) : (
          <div className="space-y-6">
            <NotAppliedNotice />
            {toolGroup("read_only")}
            {toolGroup("side_effect")}
          </div>
        )}
      </Section>
      <Section title={t("modelsTitle")} description={t("modelsText")}>
        <div className="space-y-4">
          {flag("localOnly")}
          {rules.localOnly ? flag("logsStayLocal") : null}
          {flag("fallback")}
          {rules.localOnly && rules.fallback ? (
            <Notice tone="warning">{t("bothOn")}</Notice>
          ) : null}
          {flag("adminOnly")}
          <Field label={t("providers.label")} hint={t("providers.hint")}>
            <Input
              dir="ltr"
              placeholder="local, openai"
              value={rules.providers}
              onChange={(event) => set({ providers: event.target.value })}
            />
          </Field>
        </div>
      </Section>
      <FormFooter
        isDirty={draft !== null}
        pending={mutation.isPending}
        error={asking ? null : mutation.error}
        saved={mutation.isSuccess}
        updatedAt={data.policy_updated_at}
        onDiscard={() => setDraft(null)}
      />
      {asking ? (
        <ConfirmDialog
          open
          title={t("confirm.title")}
          description={
            <ul className="space-y-2">
              {risks.map((risk) => (
                <li key={risk}>{t(`confirm.${risk}`)}</li>
              ))}
            </ul>
          }
          confirmLabel={t("confirm.save")}
          destructive
          pending={mutation.isPending}
          error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
          onConfirm={save}
          onClose={() => {
            mutation.reset();
            setAsking(false);
          }}
        />
      ) : null}
    </form>
  );
}
