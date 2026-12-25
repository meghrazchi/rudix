"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Notice } from "@/components/admin/kit/Notice";
import { NumberField, readNumber } from "@/components/admin/kit/NumberField";
import { RoleChecks } from "@/components/admin/kit/RoleChecks";
import { Disclosure } from "@/components/admin/kit/Section";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import {
  upsertToolPolicy,
  type OrgToolPolicyOverride,
  type ToolPolicyOverrideState,
} from "@/lib/api/admin-agent-policy";
import { getApiErrorMessage } from "@/lib/api/errors";

const LIMITS = {
  max_calls_per_run: { min: 1, max: 500 },
  timeout_ms: { min: 100, max: 300_000 },
  max_retry_attempts: { min: 0, max: 10 },
  max_input_bytes: { min: 512, max: 10_000_000 },
  max_output_bytes: { min: 512, max: 10_000_000 },
} as const;
type Limit = keyof typeof LIMITS;
const LIMIT_NAMES = Object.keys(LIMITS) as Limit[];
const APPROVAL = { default: null, yes: true, no: false } as const;
type Approval = keyof typeof APPROVAL;

/** Own rule for one tool. What is left empty follows the default. */
export function ToolRuleForm({
  tool,
  own,
  onSaved,
  onClose,
}: {
  tool: ToolPolicyOverrideState;
  own: OrgToolPolicyOverride | undefined;
  onSaved: () => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminAgents");
  const [enabled, setEnabled] = useState(own?.enabled ?? true);
  const [approval, setApproval] = useState<Approval>(() =>
    own?.approval_required == null
      ? "default"
      : own.approval_required
        ? "yes"
        : "no",
  );
  const [roles, setRoles] = useState<string[] | null>(
    own?.required_roles ?? null,
  );
  const [limits, setLimits] = useState(
    () =>
      Object.fromEntries(
        LIMIT_NAMES.map((name) => [name, String(own?.[name] ?? "")]),
      ) as Record<Limit, string>,
  );
  const numbers = LIMIT_NAMES.map(
    (name) => [name, readNumber(limits[name], LIMITS[name])] as const,
  );
  const mutation = useMutation({
    mutationFn: () =>
      upsertToolPolicy(tool.tool_name, {
        enabled,
        approval_required: APPROVAL[approval],
        required_roles: roles,
        ...Object.fromEntries(numbers),
      }),
    onSuccess: onSaved,
  });

  const limit = (name: Limit) => (
    <NumberField
      key={name}
      label={t(`rule.${name}`)}
      hint={own?.[name] == null ? t("rule.now", { value: tool[name] }) : null}
      value={limits[name]}
      onChange={(value) =>
        setLimits((current) => ({ ...current, [name]: value }))
      }
      {...LIMITS[name]}
    />
  );
  return (
    <FormDrawer
      title={tool.tool_name}
      submitLabel={t("rule.save")}
      canSubmit={
        roles?.length !== 0 && numbers.every(([, value]) => value !== undefined)
      }
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={() => mutation.mutate()}
      onClose={onClose}
    >
      <p className="text-app-ink-muted">{t("rule.explain")}</p>
      <Checkbox
        label={t("rule.enabled")}
        checked={enabled}
        onChange={(event) => setEnabled(event.target.checked)}
      />
      <Field label={t("rule.approval")}>
        <Select
          value={approval}
          onChange={(event) => setApproval(event.target.value as Approval)}
        >
          {(Object.keys(APPROVAL) as Approval[]).map((value) => (
            <option key={value} value={value}>
              {t(`rule.approvals.${value}`)}
            </option>
          ))}
        </Select>
      </Field>
      {approval === "no" ? (
        <Notice tone="warning">{t("rule.noApproval")}</Notice>
      ) : null}
      <Checkbox
        label={t("rule.ownRoles")}
        checked={roles !== null}
        onChange={(event) =>
          setRoles(event.target.checked ? [...tool.required_roles] : null)
        }
      />
      {roles ? (
        <RoleChecks
          label={t("rule.roles")}
          error={roles.length === 0 ? t("rule.oneRole") : null}
          value={roles}
          onChange={setRoles}
        />
      ) : null}
      {limit("max_calls_per_run")}
      <Disclosure label={t("rule.more")}>
        <div className="space-y-5">{LIMIT_NAMES.slice(1).map(limit)}</div>
      </Disclosure>
    </FormDrawer>
  );
}
