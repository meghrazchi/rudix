"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  getLoginPolicy,
  updateLoginPolicy,
  type LoginPolicy,
} from "@/lib/api/security";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";

const TIMEOUTS = ["8", "24", "168", "720"];
const MAX_GRACE_DAYS = 90;

type PolicyDraft = {
  domains: string;
  timeout: string;
  ssoRequired: boolean;
  inviteOnly: boolean;
  mfaRequired: boolean;
  graceDays: string;
};

const toDomains = (text: string): string[] =>
  text
    .split(/[\s,]+/)
    .map((domain) => domain.trim().toLowerCase())
    .filter(Boolean);

const toDraft = (policy: LoginPolicy): PolicyDraft => ({
  domains: policy.domain_allowlist.join(", "),
  timeout: policy.session_timeout_hours?.toString() ?? "",
  ssoRequired: policy.sso_required,
  inviteOnly: policy.invite_only,
  mfaRequired: policy.mfa_required,
  graceDays: String(policy.mfa_grace_period_days),
});

/** Rules for everyone who signs in. */
export function SignInRules({
  enabled,
  ownEmail,
}: {
  /** The deployment offers these settings. */
  enabled: boolean;
  /** Address of the person who edits, to warn before a lockout. */
  ownEmail: string | null;
}) {
  const t = useTranslations("adminSecurityPolicy");
  const policyQuery = useQuery({
    queryKey: queryKeys.security.loginPolicy,
    queryFn: getLoginPolicy,
    enabled,
    retry: false,
  });
  return (
    <Section title={t("rules.title")} description={t("rules.description")}>
      {enabled ? (
        <SectionState
          isLoading={policyQuery.isLoading}
          error={policyQuery.error}
          onRetry={() => void policyQuery.refetch()}
        >
          {policyQuery.data ? (
            <PolicyForm policy={policyQuery.data} ownEmail={ownEmail} />
          ) : null}
        </SectionState>
      ) : (
        <p className="text-app-ink-muted text-sm">{t("managedElsewhere")}</p>
      )}
    </Section>
  );
}

function PolicyForm({
  policy,
  ownEmail,
}: {
  policy: LoginPolicy;
  ownEmail: string | null;
}) {
  const t = useTranslations("adminSecurityPolicy");
  const tMfa = useTranslations("authMfa");
  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();
  const form = useForm<PolicyDraft>({ defaultValues: toDraft(policy) });
  const [isAsking, setIsAsking] = useState(false);
  const draft = form.watch();

  const saveMutation = useMutation({
    mutationFn: (values: PolicyDraft) =>
      runWithStepUp(() =>
        updateLoginPolicy({
          domain_allowlist: toDomains(values.domains),
          session_timeout_hours: values.timeout ? Number(values.timeout) : null,
          sso_required: values.ssoRequired,
          invite_only: values.inviteOnly,
          mfa_required: values.mfaRequired,
          mfa_grace_period_days: Number(values.graceDays),
        }),
      ),
    onSuccess: (saved) => {
      queryClient.setQueryData(queryKeys.security.loginPolicy, saved);
      form.reset(toDraft(saved));
    },
    onSettled: () => setIsAsking(false),
  });

  // What this change can take away from people, before it is saved.
  const domains = toDomains(draft.domains);
  const ownDomain = ownEmail?.split("@")[1]?.toLowerCase();
  const risks = [
    draft.ssoRequired && !policy.sso_required ? t("risks.sso") : null,
    ownDomain && domains.length > 0 && !domains.includes(ownDomain)
      ? t("risks.ownDomain", { domain: ownDomain })
      : null,
    draft.mfaRequired && !policy.mfa_required
      ? t("risks.mfa", { days: Number(draft.graceDays) })
      : null,
  ].filter((risk) => risk !== null);

  const failure =
    saveMutation.isError && !isStepUpCancelledError(saveMutation.error)
      ? saveMutation.error
      : null;
  const timeouts = TIMEOUTS.includes(toDraft(policy).timeout)
    ? TIMEOUTS
    : [toDraft(policy).timeout, ...TIMEOUTS].filter(Boolean);
  // Blocks instead of a list: the dialog puts its description in a paragraph.
  const riskLines = risks.map((risk) => (
    <span key={risk} className="mt-2 block first:mt-0">
      {risk}
    </span>
  ));

  return (
    <form
      onSubmit={form.handleSubmit((values) => {
        saveMutation.reset();
        if (risks.length > 0) setIsAsking(true);
        else saveMutation.mutate(values);
      })}
      className="space-y-5"
    >
      <Checkbox
        {...form.register("ssoRequired")}
        label={t("rules.sso")}
        description={t("rules.ssoHint")}
      />
      <Checkbox
        {...form.register("mfaRequired")}
        label={t("rules.mfa")}
        description={t("rules.mfaHint")}
      />
      {draft.mfaRequired ? (
        <Field
          label={tMfa("policy.graceLabel")}
          hint={tMfa("policy.graceHint")}
          error={
            form.formState.errors.graceDays
              ? t("rules.graceInvalid", { max: MAX_GRACE_DAYS })
              : null
          }
        >
          <Input
            {...form.register("graceDays", {
              validate: (value) =>
                /^\d{1,2}$/.test(value) && Number(value) <= MAX_GRACE_DAYS,
            })}
            inputMode="numeric"
          />
        </Field>
      ) : null}
      <Checkbox
        {...form.register("inviteOnly")}
        label={t("rules.invite")}
        description={t("rules.inviteHint")}
      />
      <Field label={t("rules.domains")} hint={t("rules.domainsHint")}>
        <Input
          {...form.register("domains")}
          dir="ltr"
          placeholder="example.com, partner.org"
        />
      </Field>
      <Field label={t("rules.timeout")} hint={t("rules.timeoutHint")}>
        <Select {...form.register("timeout")}>
          <option value="">{t("rules.noTimeout")}</option>
          {timeouts.map((hours) => (
            <option key={hours} value={hours}>
              {Number(hours) % 24 === 0
                ? t("rules.days", { count: Number(hours) / 24 })
                : t("rules.hours", { count: Number(hours) })}
            </option>
          ))}
        </Select>
      </Field>
      {risks.length > 0 ? <Notice tone="warning">{riskLines}</Notice> : null}
      {failure ? (
        <Notice tone="danger">
          {isApiClientError(failure) &&
          failure.code === "enrol_before_requiring"
            ? tMfa("policy.enrolFirst")
            : getApiErrorMessage(failure)}
        </Notice>
      ) : saveMutation.isSuccess && !form.formState.isDirty ? (
        <Notice tone="success">{t("rules.saved")}</Notice>
      ) : null}
      <Button
        type="submit"
        variant="primary"
        loading={saveMutation.isPending}
        disabled={!form.formState.isDirty}
      >
        {t("rules.save")}
      </Button>
      <ConfirmDialog
        open={isAsking}
        title={t("risks.title")}
        description={riskLines}
        confirmLabel={t("risks.confirm")}
        pending={saveMutation.isPending}
        onConfirm={() => saveMutation.mutate(form.getValues())}
        onClose={() => setIsAsking(false)}
      />
    </form>
  );
}
