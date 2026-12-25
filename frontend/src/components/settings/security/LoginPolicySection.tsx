"use client";

import { Button } from "@/components/ui/Button";
import { Input, Select } from "@/components/ui/Input";
import { SlidersHorizontal } from "lucide-react";
import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";
import { zodResolver } from "@hookform/resolvers/zod";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { RateLimitState } from "@/components/states/RateLimitState";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import {
  getSecurityCapabilities,
  getLoginPolicy,
  updateLoginPolicy,
} from "@/lib/api/security";
import { queryKeys } from "@/lib/api/query";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import {
  fromList,
  toList,
  SectionHeader,
  DeploymentControlledBadge,
  UnavailableRow,
  SaveFeedback,
  ToggleSwitch,
  FieldLabel,
  loginPolicySchema,
  type SaveState,
  type LoginPolicyFormValues,
} from "@/components/settings/security/securityShared";

export function LoginPolicySection({
  capabilities,
  isAdmin,
  changePasswordUrl,
}: {
  capabilities: ReturnType<typeof getSecurityCapabilities>;
  isAdmin: boolean;
  changePasswordUrl: string | null;
}) {
  const t = useTranslations("settings.security");

  const [loginPolicySaveState, setLoginPolicySaveState] =
    useState<SaveState>(null);

  const defaultLoginPolicyValues: LoginPolicyFormValues = {
    domainAllowlist: "",
    sessionTimeoutHours: "24",
    ssoRequired: false,
    inviteOnly: false,
    mfaRequired: false,
    mfaGraceDays: "7",
  };

  const loginPolicyForm = useForm<LoginPolicyFormValues>({
    resolver: zodResolver(loginPolicySchema),
    defaultValues: defaultLoginPolicyValues,
    mode: "onSubmit",
  });

  const loginPolicyQuery = useQuery({
    queryKey: queryKeys.security.loginPolicy,
    queryFn: getLoginPolicy,
    enabled: capabilities.loginPolicyEnabled && isAdmin,
    retry: false,
  });

  useMemo(() => {
    if (!loginPolicyQuery.data) return;
    loginPolicyForm.reset({
      domainAllowlist: fromList(loginPolicyQuery.data.domain_allowlist),
      sessionTimeoutHours:
        loginPolicyQuery.data.session_timeout_hours?.toString() ?? "24",
      ssoRequired: loginPolicyQuery.data.sso_required,
      inviteOnly: loginPolicyQuery.data.invite_only,
      mfaRequired: loginPolicyQuery.data.mfa_required,
      mfaGraceDays: String(loginPolicyQuery.data.mfa_grace_period_days),
    });
  }, [loginPolicyQuery.data, loginPolicyForm]);

  const tMfa = useTranslations("authMfa");
  const { runWithStepUp, stepUpDialog } = useStepUp();

  const loginPolicySaveMutation = useMutation({
    mutationFn: (values: LoginPolicyFormValues) =>
      runWithStepUp(() =>
        updateLoginPolicy({
          domain_allowlist: toList(values.domainAllowlist),
          session_timeout_hours: values.sessionTimeoutHours
            ? Number(values.sessionTimeoutHours)
            : null,
          sso_required: values.ssoRequired,
          invite_only: values.inviteOnly,
          mfa_required: values.mfaRequired,
          mfa_grace_period_days: Math.min(90, Number(values.mfaGraceDays)),
        }),
      ),
    onSuccess: () => {
      setLoginPolicySaveState({
        tone: "success",
        message: t("loginPolicy.saved"),
      });
    },
    onError: (error) => {
      if (isStepUpCancelledError(error)) return;
      setLoginPolicySaveState({
        tone: "error",
        message:
          isApiClientError(error) && error.code === "enrol_before_requiring"
            ? tMfa("policy.enrolFirst")
            : getApiErrorMessage(error),
      });
    },
  });

  async function handleSaveLoginPolicy(): Promise<void> {
    setLoginPolicySaveState(null);
    const valid = await loginPolicyForm.trigger();
    if (!valid) return;
    loginPolicySaveMutation.mutate(loginPolicyForm.getValues());
  }

  const watchedSsoRequired = loginPolicyForm.watch("ssoRequired");
  const watchedInviteOnly = loginPolicyForm.watch("inviteOnly");
  const watchedMfaRequired = loginPolicyForm.watch("mfaRequired");

  return (
    <section
      className="border-app-border bg-app-surface rounded-lg border p-6"
      aria-label="Login policy section"
    >
      <SectionHeader
        icon={SlidersHorizontal}
        title={t("loginPolicy.title")}
        badge={
          !capabilities.loginPolicyEnabled && (
            <DeploymentControlledBadge label={t("deploymentControlled")} />
          )
        }
      />

      {/* Change password link */}
      <div className="mb-6">
        {changePasswordUrl ? (
          <a
            href={changePasswordUrl}
            className="border-app-border text-app-accent hover:bg-app-subtle inline-flex rounded-lg border px-4 py-2 text-sm font-semibold transition-colors"
          >
            {t("loginPolicy.changePassword")}
          </a>
        ) : (
          <UnavailableRow
            label={t("loginPolicy.changePasswordUnavailableLabel")}
            description={t("loginPolicy.changePasswordUnavailableDesc")}
            notAvailableMsg={t("notAvailableMsg")}
            unavailableLabel={t("unavailable")}
          />
        )}
      </div>

      {!capabilities.loginPolicyEnabled ? (
        <p className="text-app-ink-muted text-sm">
          {t("loginPolicy.unavailable")}
        </p>
      ) : !isAdmin ? (
        <ForbiddenState
          compact
          title={t("loginPolicy.restrictedTitle")}
          description={t("loginPolicy.restrictedDesc")}
          backHref="/dashboard"
          backLabel={t("backToDashboard")}
        />
      ) : loginPolicyQuery.isLoading ? (
        <LoadingState compact title={t("loginPolicy.loading")} />
      ) : loginPolicyQuery.isError ? (
        isApiClientError(loginPolicyQuery.error) &&
        loginPolicyQuery.error.status === 429 ? (
          <RateLimitState
            compact
            onRetry={() => {
              void loginPolicyQuery.refetch();
            }}
          />
        ) : (
          <ErrorState
            compact
            error={loginPolicyQuery.error}
            description={getApiErrorMessage(loginPolicyQuery.error)}
            onRetry={() => {
              void loginPolicyQuery.refetch();
            }}
          />
        )
      ) : (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1">
              <FieldLabel htmlFor="sec-domain-allowlist">
                {t("loginPolicy.domainAllowlist")}
              </FieldLabel>
              <Input
                id="sec-domain-allowlist"
                {...loginPolicyForm.register("domainAllowlist")}
                placeholder="example.com, partner.org"
              />
              <p className="text-app-ink-muted text-[13px]">
                {t("loginPolicy.domainAllowlistHint")}
              </p>
            </div>

            <div className="space-y-1">
              <FieldLabel htmlFor="sec-session-timeout">
                {t("loginPolicy.sessionTimeout")}
              </FieldLabel>
              <Select
                id="sec-session-timeout"
                {...loginPolicyForm.register("sessionTimeoutHours")}
              >
                <option value="8">{t("loginPolicy.hours8")}</option>
                <option value="24">{t("loginPolicy.hours24")}</option>
                <option value="168">{t("loginPolicy.days7")}</option>
                <option value="720">{t("loginPolicy.days30")}</option>
              </Select>
              <p className="text-app-ink-muted text-[13px]">
                {t("loginPolicy.sessionTimeoutHint")}
              </p>
            </div>
          </div>

          <div className="space-y-3">
            <div className="border-app-border bg-app-surface flex items-center justify-between rounded-lg border p-4">
              <div>
                <label
                  htmlFor="sec-sso-required"
                  className="text-app-ink text-sm font-semibold"
                >
                  {t("loginPolicy.enforceSSO")}
                </label>
                <p className="text-app-ink text-[13px]">
                  {t("loginPolicy.enforceSSODesc")}
                </p>
              </div>
              <ToggleSwitch
                id="sec-sso-required"
                checked={watchedSsoRequired}
                onChange={(v) =>
                  loginPolicyForm.setValue("ssoRequired", v, {
                    shouldDirty: true,
                  })
                }
              />
            </div>

            <div className="border-app-border bg-app-surface flex items-center justify-between rounded-lg border p-4">
              <div>
                <label
                  htmlFor="sec-invite-only"
                  className="text-app-ink text-sm font-semibold"
                >
                  {t("loginPolicy.inviteOnly")}
                </label>
                <p className="text-app-ink text-[13px]">
                  {t("loginPolicy.inviteOnlyDesc")}
                </p>
              </div>
              <ToggleSwitch
                id="sec-invite-only"
                checked={watchedInviteOnly}
                onChange={(v) =>
                  loginPolicyForm.setValue("inviteOnly", v, {
                    shouldDirty: true,
                  })
                }
              />
            </div>

            <div className="border-app-border bg-app-surface flex items-center justify-between rounded-lg border p-4">
              <div>
                <label
                  htmlFor="sec-mfa-required"
                  className="text-app-ink text-sm font-semibold"
                >
                  {t("loginPolicy.requireMFA")}
                </label>
                <p className="text-app-ink text-[13px]">
                  {t("loginPolicy.requireMFADesc")}
                </p>
              </div>
              <ToggleSwitch
                id="sec-mfa-required"
                checked={watchedMfaRequired}
                onChange={(v) =>
                  loginPolicyForm.setValue("mfaRequired", v, {
                    shouldDirty: true,
                  })
                }
              />
            </div>

            <div className="space-y-1">
              <FieldLabel htmlFor="sec-mfa-grace-days">
                {tMfa("policy.graceLabel")}
              </FieldLabel>
              <Input
                id="sec-mfa-grace-days"
                type="number"
                min={0}
                max={90}
                inputMode="numeric"
                {...loginPolicyForm.register("mfaGraceDays")}
                className="w-32"
              />
              <p className="text-app-ink-muted text-[13px]">
                {tMfa("policy.graceHint")}
              </p>
            </div>
          </div>

          <div className="flex items-center justify-end gap-3">
            <SaveFeedback state={loginPolicySaveState} />
            <Button
              onClick={() => {
                void handleSaveLoginPolicy();
              }}
              disabled={loginPolicySaveMutation.isPending}
              variant="primary"
            >
              {loginPolicySaveMutation.isPending
                ? t("saving")
                : t("loginPolicy.savePolicy")}
            </Button>
          </div>
        </div>
      )}
      {stepUpDialog}
    </section>
  );
}
