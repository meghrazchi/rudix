"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormFooter } from "@/components/admin/kit/FormFooter";
import { NotAppliedNotice, Notice } from "@/components/admin/kit/Notice";
import { NumberField } from "@/components/admin/kit/NumberField";
import { RoleChecks } from "@/components/admin/kit/RoleChecks";
import { Disclosure, Section } from "@/components/admin/kit/Section";
import { McpCapabilities } from "@/components/admin/mcp/McpCapabilities";
import { McpReach } from "@/components/admin/mcp/McpReach";
import {
  isRequired,
  isValid,
  NUMBERS,
  risksOf,
  toAccess,
  toRequest,
  type McpAccess,
  type NumberName,
} from "@/components/admin/mcp/mcp-access";
import { Checkbox } from "@/components/ui/Checkbox";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { getApiErrorMessage } from "@/lib/api/errors";
import { updateMCPPolicy, type OrgMCPPolicy } from "@/lib/api/mcp";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";

/** Who may connect with an outside app, and what such an app gets. */
export function McpAccessForm({ policy }: { policy: OrgMCPPolicy }) {
  const t = useTranslations("adminMcp");
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<McpAccess | null>(null);
  const [asking, setAsking] = useState(false);
  const access = draft ?? toAccess(policy);
  const risks = risksOf(policy, access);
  const mutation = useMutation({
    mutationFn: () => updateMCPPolicy(toRequest(access)),
    onSuccess: (saved) => {
      queryClient.setQueryData(queryKeys.admin.mcpPolicy, saved);
      void invalidateAfterMutation(queryClient, "mcp.policy.update");
      setDraft(null);
      setAsking(false);
    },
  });
  const set = (change: Partial<McpAccess>) => {
    mutation.reset();
    setDraft({ ...access, ...change });
  };
  const number = (name: NumberName) => (
    <NumberField
      label={t(`numbers.${name}`)}
      hint={isRequired(name) ? undefined : t(`hints.${name}`)}
      required={isRequired(name)}
      value={access.numbers[name]}
      onChange={(value) =>
        set({ numbers: { ...access.numbers, [name]: value } })
      }
      {...NUMBERS[name]}
    />
  );

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (risks.length > 0) setAsking(true);
        else mutation.mutate();
      }}
      className="max-w-[880px] space-y-8"
    >
      <Section title={t("access.title")}>
        <div className="space-y-4">
          <Checkbox
            label={t("access.enabled")}
            description={t("access.enabledHint")}
            checked={access.enabled}
            onChange={(event) => set({ enabled: event.target.checked })}
          />
          <Checkbox
            label={t("access.readOnly")}
            description={t("access.readOnlyHint")}
            checked={access.readOnly}
            onChange={(event) => set({ readOnly: event.target.checked })}
          />
          <NotAppliedNotice />
          {access.enabled && !access.readOnly ? (
            <Notice tone="warning">{t("access.writes")}</Notice>
          ) : null}
          <Checkbox
            label={t("access.allRoles")}
            checked={access.roles === null}
            onChange={(event) =>
              set({ roles: event.target.checked ? null : ["owner", "admin"] })
            }
          />
          {access.roles ? (
            <RoleChecks
              label={t("access.roles")}
              error={access.roles.length === 0 ? t("access.nobody") : null}
              value={access.roles}
              onChange={(roles) => set({ roles })}
            />
          ) : null}
        </div>
      </Section>
      <Section title={t("text.title")}>
        <div className="space-y-4">
          <Checkbox
            label={t("text.hide")}
            description={t(
              access.numbers.max_chunk_chars ? "text.shortened" : "text.hidden",
            )}
            checked={access.hideText}
            onChange={(event) => set({ hideText: event.target.checked })}
          />
          {access.hideText ? null : (
            <Notice tone="danger">{t("text.open")}</Notice>
          )}
          <div className="sm:max-w-sm">{number("max_chunk_chars")}</div>
        </div>
      </Section>
      <div>
        <Disclosure label={t("reach.title")}>
          <McpReach access={access} onChange={set} />
        </Disclosure>
        <Disclosure label={t("capabilities.title")}>
          <McpCapabilities
            value={access.capabilities}
            onChange={(capabilities) => set({ capabilities })}
          />
        </Disclosure>
        <Disclosure label={t("limits")}>
          <div className="space-y-4">
            <Checkbox
              label={t("rateLimit")}
              checked={access.rateLimit}
              onChange={(event) => set({ rateLimit: event.target.checked })}
            />
            <NotAppliedNotice />
            <div className="grid gap-5 sm:grid-cols-2">
              {access.rateLimit ? (
                <>
                  {number("rate_limit_requests")}
                  {number("rate_limit_window_seconds")}
                </>
              ) : null}
              {number("max_request_bytes")}
              {number("max_response_bytes")}
            </div>
          </div>
        </Disclosure>
      </div>
      <FormFooter
        isDirty={draft !== null}
        canSave={isValid(access)}
        pending={mutation.isPending}
        error={asking ? null : mutation.error}
        saved={mutation.isSuccess}
        updatedAt={policy.updated_at}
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
          onConfirm={() => mutation.mutate()}
          onClose={() => {
            mutation.reset();
            setAsking(false);
          }}
        />
      ) : null}
    </form>
  );
}
