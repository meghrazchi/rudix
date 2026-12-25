"use client";

import { Input } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  checkDomainVerification,
  deleteDomainVerification,
  disableSCIM,
  enableSCIM,
  getSCIMConfig,
  initiateDomainVerification,
  listDomainVerifications,
  rotateSCIMToken,
  type DomainCheckResult,
  type DomainVerification,
  type SCIMEnableResponse,
} from "@/lib/api/scim";
import { getApiErrorMessage } from "@/lib/api/errors";
import { canViewAdminUsage } from "@/lib/dashboard";
import { isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";

const SCIM_KEY = ["scim-config"] as const;
const DOMAINS_KEY = ["scim-domain-verifications"] as const;

export function AdminSCIMPage() {
  const t = useTranslations("adminScim");
  const { state } = useAuthSession();
  const queryClient = useQueryClient();
  const role = state.session?.role;
  const isAdmin = canViewAdminUsage(role);
  const isOwner = role === "owner";

  const [actionError, setActionError] = useState<string | null>(null);
  const [newToken, setNewToken] = useState<string | null>(null);
  const [showDisableConfirm, setShowDisableConfirm] = useState(false);
  const [showRotateConfirm, setShowRotateConfirm] = useState(false);
  const [newDomain, setNewDomain] = useState("");
  const [domainError, setDomainError] = useState<string | null>(null);

  const configQuery = useQuery({
    queryKey: SCIM_KEY,
    queryFn: getSCIMConfig,
    enabled: isAdmin,
    retry: (count, err) => !isForbiddenError(err) && count < 2,
  });

  const domainsQuery = useQuery({
    queryKey: DOMAINS_KEY,
    queryFn: listDomainVerifications,
    enabled: isAdmin,
    retry: (count, err) => !isForbiddenError(err) && count < 2,
  });

  const enableMutation = useMutation({
    mutationFn: enableSCIM,
    onSuccess: (data: SCIMEnableResponse) => {
      queryClient.setQueryData(SCIM_KEY, data.config);
      setNewToken(data.bearer_token);
      setActionError(null);
    },
    onError: (err) => {
      setActionError(getApiErrorMessage(err));
    },
  });

  const rotateMutation = useMutation({
    mutationFn: rotateSCIMToken,
    onSuccess: (data: SCIMEnableResponse) => {
      queryClient.setQueryData(SCIM_KEY, data.config);
      setNewToken(data.bearer_token);
      setShowRotateConfirm(false);
      setActionError(null);
    },
    onError: (err) => {
      setActionError(getApiErrorMessage(err));
      setShowRotateConfirm(false);
    },
  });

  const disableMutation = useMutation({
    mutationFn: disableSCIM,
    onSuccess: () => {
      queryClient.setQueryData(SCIM_KEY, null);
      setShowDisableConfirm(false);
      setNewToken(null);
      setActionError(null);
    },
    onError: (err) => {
      setActionError(getApiErrorMessage(err));
      setShowDisableConfirm(false);
    },
  });

  const initiateMutation = useMutation({
    mutationFn: (domain: string) => initiateDomainVerification({ domain }),
    onSuccess: (record) => {
      queryClient.setQueryData(
        DOMAINS_KEY,
        (prev: DomainVerification[] | undefined) => {
          const existing = prev ?? [];
          const idx = existing.findIndex((d) => d.id === record.id);
          if (idx >= 0) {
            const next = [...existing];
            next[idx] = record;
            return next;
          }
          return [record, ...existing];
        },
      );
      setNewDomain("");
      setDomainError(null);
    },
    onError: (err) => {
      setDomainError(getApiErrorMessage(err));
    },
  });

  const checkMutation = useMutation({
    mutationFn: checkDomainVerification,
    onSuccess: (result: DomainCheckResult) => {
      queryClient.setQueryData(
        DOMAINS_KEY,
        (prev: DomainVerification[] | undefined) => {
          return (prev ?? []).map((d) =>
            d.id === result.id ? { ...d, ...result } : d,
          );
        },
      );
    },
    onError: (err) => {
      setActionError(getApiErrorMessage(err));
    },
  });

  const deleteDomainMutation = useMutation({
    mutationFn: deleteDomainVerification,
    onSuccess: (_: void, deletedId: string) => {
      queryClient.setQueryData(
        DOMAINS_KEY,
        (prev: DomainVerification[] | undefined) =>
          (prev ?? []).filter((d) => d.id !== deletedId),
      );
    },
    onError: (err) => {
      setActionError(getApiErrorMessage(err));
    },
  });

  if (!isAdmin)
    return (
      <ForbiddenState
        title={t("title")}
        description={t("errors.permissionRequired")}
      />
    );
  if (configQuery.isLoading || domainsQuery.isLoading) return <LoadingState />;
  if (
    (configQuery.isError && isForbiddenError(configQuery.error)) ||
    (domainsQuery.isError && isForbiddenError(domainsQuery.error))
  )
    return (
      <ForbiddenState
        title={t("title")}
        description={t("errors.permissionRequired")}
      />
    );
  if (configQuery.isError)
    return (
      <ErrorState
        error={configQuery.error}
        description={t("errors.loadFailed")}
        onRetry={() => void configQuery.refetch()}
      />
    );

  const config = configQuery.data ?? null;
  const domains = domainsQuery.data ?? [];
  const isBusy =
    enableMutation.isPending ||
    rotateMutation.isPending ||
    disableMutation.isPending;

  return (
    <div className="space-y-8 p-6">
      <div>
        <h1 className="text-app-ink text-2xl font-semibold">{t("title")}</h1>
        <p className="text-app-ink-muted mt-1 text-sm">{t("description")}</p>
      </div>

      <div
        data-testid="scim-support-note"
        className="border-app-border bg-app-surface text-app-ink rounded-lg border px-4 py-3 text-sm"
      >
        <p className="font-semibold">{t("support.title")}</p>
        <p className="mt-1">{t("support.body")}</p>
      </div>

      {actionError ? (
        <p className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border px-3 py-2 text-sm">
          {actionError}
        </p>
      ) : null}

      {/* ── SCIM configuration panel ── */}
      <section className="border-app-border bg-app-surface space-y-5 rounded-lg border p-6">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-app-ink text-base font-semibold">
              {t("provisioning.title")}
            </h2>
            <p className="text-app-ink-muted mt-0.5 text-[13px]">
              {t("provisioning.description")}
            </p>
          </div>
          {config ? (
            <span className="text-app-ink-muted inline-flex items-center text-[13px] font-semibold">
              {t("statuses.active")}
            </span>
          ) : (
            <span className="text-app-ink-muted inline-flex items-center text-[13px] font-semibold">
              {t("statuses.notConfigured")}
            </span>
          )}
        </div>

        {config ? (
          <div className="space-y-4">
            <ReadField
              label={t("fields.baseUrl")}
              value={config.scim_base_url}
            />
            <ReadField
              label={t("fields.tokenHint")}
              value={`…${config.token_hint}`}
            />

            <div className="grid grid-cols-2 gap-4 text-sm">
              <StatCard
                label={t("stats.provisioned")}
                value={config.provisioned_count}
                color="emerald"
              />
              <StatCard
                label={t("stats.deprovisioned")}
                value={config.deprovisioned_count}
                color="amber"
              />
            </div>

            {config.last_sync_at ? (
              <p className="text-app-ink-muted text-[13px]">
                {t("sync.lastSync")}{" "}
                <span className="font-medium">
                  {new Date(config.last_sync_at).toLocaleString()}
                </span>
                {config.last_sync_error ? (
                  <span className="text-app-danger ms-2">
                    {t("sync.error")}: {config.last_sync_error}
                  </span>
                ) : null}
              </p>
            ) : null}

            {isOwner ? (
              <div className="flex flex-wrap gap-2 pt-1">
                <Button
                  onClick={() => setShowRotateConfirm(true)}
                  disabled={isBusy}
                  size="sm"
                >
                  {t("actions.rotateToken")}
                </Button>
                <Button
                  onClick={() => setShowDisableConfirm(true)}
                  disabled={isBusy}
                  size="sm"
                  className="text-app-danger"
                >
                  {t("actions.disableScim")}
                </Button>
              </div>
            ) : null}
          </div>
        ) : isOwner ? (
          <Button
            onClick={() => enableMutation.mutate()}
            disabled={isBusy}
            variant="primary"
          >
            {enableMutation.isPending
              ? t("actions.enabling")
              : t("actions.enableScim")}
          </Button>
        ) : (
          <p className="text-app-ink-muted text-sm">{t("errors.ownerOnly")}</p>
        )}
      </section>

      {/* ── New token reveal ── */}
      {newToken ? (
        <section className="border-app-success bg-app-success-soft space-y-3 rounded-lg border p-5">
          <p className="text-app-success text-sm font-semibold">
            {t("token.saveWarning")}
          </p>
          <CopyField value={newToken} />
          <p className="text-app-success text-[13px]">
            {t("token.instructions")}
          </p>
          <button
            type="button"
            onClick={() => setNewToken(null)}
            className="app-focus text-app-success rounded text-sm font-semibold underline"
          >
            {t("token.dismiss")}
          </button>
        </section>
      ) : null}

      {/* ── Domain verification panel ── */}
      <section className="border-app-border bg-app-surface space-y-5 rounded-lg border p-6">
        <div>
          <h2 className="text-app-ink text-base font-semibold">
            {t("domains.title")}
          </h2>
          <p className="text-app-ink-muted mt-0.5 text-[13px]">
            {t("domains.description")}
          </p>
        </div>

        {isOwner ? (
          <div className="flex gap-2">
            <Input
              type="text"
              value={newDomain}
              onChange={(e) => setNewDomain(e.target.value)}
              placeholder="company.com"
              className="flex-1"
            />
            <Button
              onClick={() => {
                setDomainError(null);
                initiateMutation.mutate(newDomain);
              }}
              disabled={!newDomain.trim() || initiateMutation.isPending}
              variant="primary"
            >
              {initiateMutation.isPending
                ? t("actions.adding")
                : t("actions.addDomain")}
            </Button>
          </div>
        ) : null}

        {domainError ? (
          <p className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border px-3 py-2 text-sm">
            {domainError}
          </p>
        ) : null}

        {domains.length === 0 ? (
          <p className="text-app-ink-subtle text-sm">{t("domains.empty")}</p>
        ) : (
          <div className="space-y-3">
            {domains.map((d) => (
              <DomainVerificationCard
                key={d.id}
                record={d}
                isOwner={isOwner}
                isChecking={
                  checkMutation.isPending && checkMutation.variables === d.id
                }
                isDeleting={
                  deleteDomainMutation.isPending &&
                  deleteDomainMutation.variables === d.id
                }
                onCheck={() => checkMutation.mutate(d.id)}
                onDelete={() => deleteDomainMutation.mutate(d.id)}
              />
            ))}
          </div>
        )}
      </section>

      {showDisableConfirm ? (
        <ConfirmModal
          title={t("disable.title")}
          body={t("disable.description")}
          confirmLabel={
            disableMutation.isPending
              ? t("actions.disabling")
              : t("actions.disableScim")
          }
          confirmVariant="danger"
          isBusy={disableMutation.isPending}
          onConfirm={() => disableMutation.mutate()}
          onCancel={() => setShowDisableConfirm(false)}
        />
      ) : null}

      {showRotateConfirm ? (
        <ConfirmModal
          title={t("rotate.title")}
          body={t("rotate.description")}
          confirmLabel={
            rotateMutation.isPending
              ? t("actions.rotating")
              : t("actions.rotateToken")
          }
          confirmVariant="warning"
          isBusy={rotateMutation.isPending}
          onConfirm={() => rotateMutation.mutate()}
          onCancel={() => setShowRotateConfirm(false)}
        />
      ) : null}
    </div>
  );
}

// ── Sub-components ─────────────────────────────────────────────────────────────

function ReadField({ label, value }: { label: string; value: string }) {
  const t = useTranslations("adminScim");
  const [copied, setCopied] = useState(false);

  function handleCopy() {
    navigator.clipboard.writeText(value).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    });
  }

  return (
    <div>
      <p className="text-app-ink-muted mb-0.5 text-[13px] font-semibold">
        {label}
      </p>
      <div className="flex items-center gap-2">
        <p className="border-app-border bg-app-surface text-app-ink flex-1 rounded border px-3 py-1.5 font-mono text-sm text-[13px] break-all">
          {value}
        </p>
        <Button onClick={handleCopy} size="sm">
          {copied ? t("actions.copied") : t("actions.copy")}
        </Button>
      </div>
    </div>
  );
}

function CopyField({ value }: { value: string }) {
  const t = useTranslations("adminScim");
  const [copied, setCopied] = useState(false);

  function handleCopy() {
    navigator.clipboard.writeText(value).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }

  return (
    <div className="flex items-center gap-2">
      <code className="border-app-success bg-app-surface text-app-success flex-1 rounded border px-3 py-2 font-mono text-[13px] break-all">
        {value}
      </code>
      <Button onClick={handleCopy} size="sm">
        {copied ? t("actions.copied") : t("actions.copy")}
      </Button>
    </div>
  );
}

function StatCard({
  label,
  value,
  color,
}: {
  label: string;
  value: number;
  color: "emerald" | "amber";
}) {
  const colorClasses =
    color === "emerald"
      ? "bg-app-success-soft border-app-success text-app-success"
      : "bg-app-warning-soft border-app-warning text-app-warning";

  return (
    <div className={`rounded-lg border px-4 py-3 ${colorClasses}`}>
      <p className="text-[13px] font-semibold opacity-70">{label}</p>
      <p className="mt-1 text-2xl font-semibold">{value}</p>
    </div>
  );
}

function DomainVerificationCard({
  record,
  isOwner,
  isChecking,
  isDeleting,
  onCheck,
  onDelete,
}: {
  record: DomainVerification;
  isOwner: boolean;
  isChecking: boolean;
  isDeleting: boolean;
  onCheck: () => void;
  onDelete: () => void;
}) {
  const t = useTranslations("adminScim");
  const [showInstructions, setShowInstructions] = useState(false);

  const statusColors = {
    pending: "bg-app-warning-soft text-app-warning",
    verified: "bg-app-success-soft text-app-success",
    failed: "bg-app-danger-soft text-app-danger",
  };

  return (
    <div className="border-app-border bg-app-surface space-y-3 rounded-lg border p-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span
            className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold ${
              statusColors[record.status]
            }`}
          >
            {t(`domainStatuses.${record.status}`)}
          </span>
          <span className="text-app-ink text-sm font-medium">
            {record.domain}
          </span>
        </div>
        {isOwner ? (
          <div className="flex gap-1.5">
            <Button onClick={() => setShowInstructions((p) => !p)} size="sm">
              {showInstructions ? t("actions.hide") : t("actions.instructions")}
            </Button>
            {record.status !== "verified" ? (
              <Button onClick={onCheck} disabled={isChecking} size="sm">
                {isChecking ? t("actions.checking") : t("actions.checkDns")}
              </Button>
            ) : null}
            <Button
              onClick={onDelete}
              disabled={isDeleting}
              size="sm"
              className="text-app-danger"
            >
              {isDeleting ? "…" : t("actions.remove")}
            </Button>
          </div>
        ) : null}
      </div>

      {record.failure_reason ? (
        <p className="text-app-danger text-[13px]">{record.failure_reason}</p>
      ) : null}

      {record.last_checked_at ? (
        <p className="text-app-ink-subtle text-[13px]">
          {t("domains.lastChecked", {
            date: new Date(record.last_checked_at).toLocaleString(),
          })}
        </p>
      ) : null}

      {showInstructions ? (
        <div className="border-app-border bg-app-surface space-y-2 rounded-lg border p-3 text-[13px]">
          <p className="text-app-ink font-semibold">
            {t("domains.dnsInstructions")}
          </p>
          <div className="space-y-1">
            <div className="flex gap-2">
              <span className="text-app-ink-muted w-20 shrink-0 font-semibold">
                {t("domains.name")}
              </span>
              <code className="text-app-ink break-all">
                {record.txt_record_name}
              </code>
            </div>
            <div className="flex gap-2">
              <span className="text-app-ink-muted w-20 shrink-0 font-semibold">
                {t("domains.value")}
              </span>
              <code className="text-app-ink break-all">
                {record.txt_record_value}
              </code>
            </div>
          </div>
          <p className="text-app-ink-subtle">{t("domains.propagationHelp")}</p>
        </div>
      ) : null}
    </div>
  );
}

function ConfirmModal({
  title,
  body,
  confirmLabel,
  confirmVariant,
  isBusy,
  onConfirm,
  onCancel,
}: {
  title: string;
  body: string;
  confirmLabel: string;
  confirmVariant: "danger" | "warning";
  isBusy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("adminScim");
  const btnColor =
    confirmVariant === "danger"
      ? "bg-app-danger hover:bg-app-danger-hover"
      : "bg-app-warning hover:bg-app-warning";

  return (
    <div className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center px-4">
      <div className="border-app-border bg-app-surface w-full max-w-sm rounded-lg border p-6">
        <h2 className="text-app-ink mb-2 text-lg font-semibold">{title}</h2>
        <p className="text-app-ink-muted mb-5 text-sm">{body}</p>
        <div className="flex gap-3">
          <button
            type="button"
            onClick={onConfirm}
            disabled={isBusy}
            className={`text-app-on-accent flex-1 rounded-lg py-2 text-sm font-semibold disabled:opacity-60 ${btnColor}`}
          >
            {confirmLabel}
          </button>
          <button
            type="button"
            onClick={onCancel}
            disabled={isBusy}
            className="app-focus border-app-border text-app-ink-muted hover:bg-app-subtle flex-1 rounded rounded-lg border py-2 text-sm font-semibold disabled:opacity-60"
          >
            {t("actions.cancel")}
          </button>
        </div>
      </div>
    </div>
  );
}
