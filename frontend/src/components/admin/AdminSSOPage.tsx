"use client";

import { Input, Select, Textarea } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { useState } from "react";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  deleteSSOConfig,
  getSSOConfig,
  testSSOConnection,
  upsertSSOConfig,
  type SSOConfig,
  type TestConnectionResponse,
  type UpsertSSOConfigRequest,
} from "@/lib/api/sso";
import { getApiErrorMessage } from "@/lib/api/errors";
import { canViewAdminUsage } from "@/lib/dashboard";
import { isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { CertificateStatus } from "@/components/admin/SSOCertificateStatus";

type InputMode = "url" | "xml";

type Draft = {
  domain: string;
  sso_type: "saml" | "oidc";
  enabled: boolean;
  idp_metadata_url: string;
  idp_metadata_xml: string;
  idp_sso_url: string;
  idp_entity_id: string;
  idp_certificate: string;
  change_note: string;
  input_mode: InputMode;
};

const EMPTY_DRAFT: Draft = {
  domain: "",
  sso_type: "saml",
  enabled: false,
  idp_metadata_url: "",
  idp_metadata_xml: "",
  idp_sso_url: "",
  idp_entity_id: "",
  idp_certificate: "",
  change_note: "",
  input_mode: "url",
};

function configToDraft(config: SSOConfig): Draft {
  return {
    domain: config.domain,
    sso_type: config.sso_type,
    enabled: config.enabled,
    idp_metadata_url: config.idp_metadata_url ?? "",
    idp_metadata_xml: "",
    idp_sso_url: config.idp_sso_url ?? "",
    idp_entity_id: config.idp_entity_id ?? "",
    // The stored certificate is never sent back; empty keeps it on save.
    idp_certificate: "",
    change_note: "",
    input_mode: config.idp_metadata_url ? "url" : "xml",
  };
}

function trimOrNull(value: string): string | null {
  const t = value.trim();
  return t.length > 0 ? t : null;
}

function getFallbackErrorMessage(error: unknown, fallback: string): string {
  const message = getApiErrorMessage(error);
  return message === "Something went wrong while contacting the API."
    ? fallback
    : message;
}

export function AdminSSOPage() {
  const t = useTranslations("adminSso");
  const { state } = useAuthSession();
  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();
  const role = state.session?.role;
  const isAdmin = canViewAdminUsage(role);
  const isOwner = role === "owner";

  const [draft, setDraft] = useState<Draft | null>(null);
  const [testResult, setTestResult] = useState<TestConnectionResponse | null>(
    null,
  );
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const ssoKey = ["sso-config"] as const;

  const configQuery = useQuery({
    queryKey: ssoKey,
    queryFn: getSSOConfig,
    enabled: isAdmin,
    retry: (count, err) => !isForbiddenError(err) && count < 2,
  });

  const upsertMutation = useMutation({
    mutationFn: (payload: UpsertSSOConfigRequest) =>
      runWithStepUp(() => upsertSSOConfig(payload)),
    onSuccess: (updated) => {
      queryClient.setQueryData(ssoKey, updated);
      setDraft(null);
      setSubmitError(null);
    },
    onError: (err) => {
      if (isStepUpCancelledError(err)) return;
      setSubmitError(getFallbackErrorMessage(err, t("errors.saveFailed")));
    },
  });

  const deleteMutation = useMutation({
    mutationFn: () => runWithStepUp(() => deleteSSOConfig()),
    onSuccess: () => {
      queryClient.setQueryData(ssoKey, null);
      setShowDeleteConfirm(false);
      setDraft(null);
    },
    onError: (err) => {
      if (isStepUpCancelledError(err)) return;
      setSubmitError(getFallbackErrorMessage(err, t("errors.removeFailed")));
    },
  });

  const testMutation = useMutation({
    mutationFn: () =>
      testSSOConnection({
        idp_metadata_url: trimOrNull(draft?.idp_metadata_url ?? ""),
        idp_metadata_xml:
          draft?.input_mode === "xml"
            ? trimOrNull(draft.idp_metadata_xml)
            : null,
        idp_sso_url: trimOrNull(draft?.idp_sso_url ?? ""),
      }),
    onSuccess: (result) => {
      setTestResult(result);
      queryClient.invalidateQueries({ queryKey: ssoKey });
    },
    onError: (err) => {
      setSubmitError(getFallbackErrorMessage(err, t("errors.testFailed")));
    },
  });

  if (!isAdmin)
    return (
      <ForbiddenState
        title={t("title")}
        description={t("errors.permissionRequired")}
      />
    );
  if (configQuery.isLoading) return <LoadingState />;
  if (configQuery.isError && isForbiddenError(configQuery.error))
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
  const activeDraft = draft ?? (config ? configToDraft(config) : EMPTY_DRAFT);
  const isEditing = draft !== null;

  function handleEdit(current: SSOConfig) {
    setDraft(configToDraft(current));
    setSubmitError(null);
    setTestResult(null);
  }

  function handleCancel() {
    setDraft(null);
    setSubmitError(null);
    setTestResult(null);
  }

  function setField<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((prev) => ({ ...(prev ?? EMPTY_DRAFT), [key]: value }));
  }

  // Save is only enabled on an edited draft (an untouched form has no domain).
  function handleSave() {
    const payload: UpsertSSOConfigRequest = {
      domain: activeDraft.domain,
      sso_type: activeDraft.sso_type,
      enabled: activeDraft.enabled,
      idp_metadata_url:
        activeDraft.input_mode === "url"
          ? trimOrNull(activeDraft.idp_metadata_url)
          : null,
      idp_metadata_xml:
        activeDraft.input_mode === "xml"
          ? trimOrNull(activeDraft.idp_metadata_xml)
          : null,
      idp_sso_url: trimOrNull(activeDraft.idp_sso_url),
      idp_entity_id: trimOrNull(activeDraft.idp_entity_id),
      idp_certificate: trimOrNull(activeDraft.idp_certificate),
      change_note: trimOrNull(activeDraft.change_note),
    };
    upsertMutation.mutate(payload);
  }

  const isBusy =
    upsertMutation.isPending ||
    deleteMutation.isPending ||
    testMutation.isPending;

  return (
    <div className="space-y-6 p-6">
      <div>
        <h1 className="text-app-ink text-2xl font-semibold">{t("title")}</h1>
        <p className="text-app-ink-muted mt-1 text-sm">{t("description")}</p>
      </div>

      {config && !isEditing ? (
        <SSOConfigReadView
          config={config}
          isOwner={isOwner}
          onEdit={() => handleEdit(config)}
          onDeleteClick={() => setShowDeleteConfirm(true)}
        />
      ) : (
        <SSOConfigForm
          draft={activeDraft}
          isOwner={isOwner}
          isBusy={isBusy}
          submitError={submitError}
          testResult={testResult}
          onFieldChange={setField}
          onTest={() => testMutation.mutate()}
          onSave={handleSave}
          onCancel={config ? handleCancel : undefined}
        />
      )}

      {showDeleteConfirm ? (
        <DeleteConfirmModal
          isBusy={deleteMutation.isPending}
          onConfirm={() => deleteMutation.mutate()}
          onCancel={() => setShowDeleteConfirm(false)}
        />
      ) : null}
    </div>
  );
}

// ── Sub-components ────────────────────────────────────────────────────────────

function SSOConfigReadView({
  config,
  isOwner,
  onEdit,
  onDeleteClick,
}: {
  config: SSOConfig;
  isOwner: boolean;
  onEdit: () => void;
  onDeleteClick: () => void;
}) {
  const t = useTranslations("adminSso");
  return (
    <div className="border-app-border bg-app-surface space-y-4 rounded-lg border p-6">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <span
            className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold ${
              config.enabled
                ? "bg-app-success-soft text-app-success"
                : "bg-app-muted text-app-ink-muted"
            }`}
          >
            {config.enabled ? t("statuses.enabled") : t("statuses.disabled")}
          </span>
          <span className="text-app-ink text-sm font-medium">
            {config.domain}
          </span>
          <span className="text-app-ink-subtle text-[13px]">
            {config.sso_type}
          </span>
        </div>
        {isOwner ? (
          <div className="flex gap-2">
            <Button onClick={onEdit} size="sm">
              {t("actions.edit")}
            </Button>
            <Button
              onClick={onDeleteClick}
              size="sm"
              className="text-app-danger"
            >
              {t("actions.remove")}
            </Button>
          </div>
        ) : null}
      </div>

      <CertificateStatus config={config} />

      <ReadField label={t("fields.spEntityId")} value={config.sp_entity_id} />
      <ReadField label={t("fields.acsUrl")} value={config.sp_acs_url} />
      {config.idp_metadata_url ? (
        <ReadField
          label={t("fields.idpMetadataUrl")}
          value={config.idp_metadata_url}
        />
      ) : null}
      {config.idp_sso_url ? (
        <ReadField label={t("fields.idpSsoUrl")} value={config.idp_sso_url} />
      ) : null}
      {config.idp_entity_id ? (
        <ReadField
          label={t("fields.idpEntityId")}
          value={config.idp_entity_id}
        />
      ) : null}

      {config.last_test_at ? (
        <div className="text-app-ink-muted flex items-center gap-2 text-[13px]">
          <span>{t("lastTest.label")}</span>
          <span
            className={
              config.last_test_result === "success"
                ? "text-app-success font-semibold"
                : "text-app-danger font-semibold"
            }
          >
            {config.last_test_result === "success"
              ? t("lastTest.success")
              : t("lastTest.failure")}
          </span>
          <span>
            {t("lastTest.at", {
              date: new Date(config.last_test_at).toLocaleString(),
            })}
          </span>
        </div>
      ) : null}
    </div>
  );
}

function ReadField({ label, value }: { label: string; value: string }) {
  const t = useTranslations("adminSso");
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

function SSOConfigForm({
  draft,
  isOwner,
  isBusy,
  submitError,
  testResult,
  onFieldChange,
  onTest,
  onSave,
  onCancel,
}: {
  draft: Draft;
  isOwner: boolean;
  isBusy: boolean;
  submitError: string | null;
  testResult: TestConnectionResponse | null;
  onFieldChange: <K extends keyof Draft>(key: K, value: Draft[K]) => void;
  onTest: () => void;
  onSave: () => void;
  onCancel?: () => void;
}) {
  const t = useTranslations("adminSso");
  return (
    <div className="border-app-border bg-app-surface space-y-5 rounded-lg border p-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <FormField
          label={t("fields.emailDomain")}
          required
          hint={t("hints.emailDomain")}
        >
          <Input
            type="text"
            disabled={!isOwner || isBusy}
            value={draft.domain}
            onChange={(e) => onFieldChange("domain", e.target.value)}
            placeholder="company.com"
          />
        </FormField>

        <FormField label={t("fields.ssoType")}>
          <Select
            disabled={!isOwner || isBusy}
            value={draft.sso_type}
            onChange={(e) =>
              onFieldChange("sso_type", e.target.value as "saml" | "oidc")
            }
          >
            <option value="saml">SAML 2.0</option>
            <option value="oidc">OIDC</option>
          </Select>
        </FormField>
      </div>

      <div className="flex items-center gap-3">
        <input
          id="sso-enabled"
          type="checkbox"
          disabled={!isOwner || isBusy}
          checked={draft.enabled}
          onChange={(e) => onFieldChange("enabled", e.target.checked)}
          className="app-focus accent-app-accent h-4 w-4 shrink-0"
        />
        <label htmlFor="sso-enabled" className="text-app-ink text-sm">
          {t("form.enableSso")}
        </label>
      </div>

      <div>
        <p className="text-app-ink-muted mb-2 text-[13px] font-semibold">
          {t("form.metadataInput")}
        </p>
        <div className="mb-3 flex gap-3 text-sm">
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="radio"
              disabled={!isOwner || isBusy}
              checked={draft.input_mode === "url"}
              onChange={() => onFieldChange("input_mode", "url")}
            />
            {t("form.metadataUrl")}
          </label>
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="radio"
              disabled={!isOwner || isBusy}
              checked={draft.input_mode === "xml"}
              onChange={() => onFieldChange("input_mode", "xml")}
            />
            {t("form.pasteXml")}
          </label>
        </div>

        {draft.input_mode === "url" ? (
          <FormField
            label={t("fields.idpMetadataUrl")}
            hint={t("hints.metadataUrl")}
          >
            <Input
              type="url"
              disabled={!isOwner || isBusy}
              value={draft.idp_metadata_url}
              onChange={(e) =>
                onFieldChange("idp_metadata_url", e.target.value)
              }
              placeholder="https://idp.company.com/metadata"
              className="font-mono"
            />
          </FormField>
        ) : (
          <FormField
            label={t("fields.idpMetadataXml")}
            hint={t("hints.metadataXml")}
          >
            <Textarea
              disabled={!isOwner || isBusy}
              value={draft.idp_metadata_xml}
              onChange={(e) =>
                onFieldChange("idp_metadata_xml", e.target.value)
              }
              rows={6}
              placeholder={'<?xml version="1.0"?>\n<EntityDescriptor ...>'}
              className="resize-y font-mono"
            />
          </FormField>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <FormField
          label={t("fields.idpSsoUrlOptional")}
          hint={t("hints.overrideMetadata")}
        >
          <Input
            type="url"
            disabled={!isOwner || isBusy}
            value={draft.idp_sso_url}
            onChange={(e) => onFieldChange("idp_sso_url", e.target.value)}
            placeholder="https://idp.company.com/sso"
            className="font-mono"
          />
        </FormField>

        <FormField
          label={t("fields.idpEntityIdOptional")}
          hint={t("hints.overrideMetadata")}
        >
          <Input
            type="text"
            disabled={!isOwner || isBusy}
            value={draft.idp_entity_id}
            onChange={(e) => onFieldChange("idp_entity_id", e.target.value)}
            placeholder="https://idp.company.com"
            className="font-mono"
          />
        </FormField>
      </div>

      <FormField
        label={t("fields.idpCertificateOptional")}
        hint={t("hints.idpCertificate")}
      >
        <Textarea
          disabled={!isOwner || isBusy}
          value={draft.idp_certificate}
          onChange={(e) => onFieldChange("idp_certificate", e.target.value)}
          rows={4}
          placeholder={"-----BEGIN CERTIFICATE-----"}
          className="resize-y font-mono"
        />
      </FormField>

      <FormField label={t("fields.changeNoteOptional")}>
        <Input
          type="text"
          disabled={!isOwner || isBusy}
          value={draft.change_note}
          onChange={(e) => onFieldChange("change_note", e.target.value)}
          placeholder={t("form.changeNotePlaceholder")}
        />
      </FormField>

      {testResult ? (
        <div
          className={`rounded-lg border px-3 py-2 text-sm ${
            testResult.success
              ? "border-app-success bg-app-success-soft text-app-success"
              : "border-app-danger bg-app-danger-soft text-app-danger"
          }`}
        >
          <span className="font-semibold">
            {testResult.success
              ? t("connection.succeeded")
              : t("connection.failed")}
            :
          </span>{" "}
          {testResult.detail}
        </div>
      ) : null}

      {submitError ? (
        <p className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border px-3 py-2 text-sm">
          {submitError}
        </p>
      ) : null}

      {isOwner ? (
        <div className="flex flex-wrap items-center gap-3 pt-1">
          <Button onClick={onTest} disabled={isBusy}>
            {isBusy ? t("actions.testing") : t("actions.testConnection")}
          </Button>
          <Button
            onClick={onSave}
            disabled={isBusy || !draft.domain.trim()}
            variant="primary"
          >
            {isBusy ? t("actions.saving") : t("actions.saveConfiguration")}
          </Button>
          {onCancel ? (
            <button
              type="button"
              onClick={onCancel}
              disabled={isBusy}
              className="app-focus text-app-ink-muted decoration-app-border rounded text-sm underline disabled:opacity-60"
            >
              {t("actions.cancel")}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function FormField({
  label,
  hint,
  required,
  children,
}: {
  label: string;
  hint?: string;
  required?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div>
      <label className="text-app-ink-muted mb-1 block text-[13px] font-semibold">
        {label}
        {required ? <span className="text-app-danger ms-1">*</span> : null}
      </label>
      {children}
      {hint ? (
        <p className="text-app-ink-subtle mt-0.5 text-[13px]">{hint}</p>
      ) : null}
    </div>
  );
}

function DeleteConfirmModal({
  isBusy,
  onConfirm,
  onCancel,
}: {
  isBusy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("adminSso");
  return (
    <div className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center px-4">
      <div className="border-app-border bg-app-surface w-full max-w-sm rounded-lg border p-6">
        <h2 className="text-app-ink mb-2 text-lg font-semibold">
          {t("delete.title")}
        </h2>
        <p className="text-app-ink-muted mb-5 text-sm">
          {t("delete.description")}
        </p>
        <div className="flex gap-3">
          <Button
            onClick={onConfirm}
            disabled={isBusy}
            variant="danger"
            className="flex-1"
          >
            {isBusy ? t("delete.removing") : t("delete.confirm")}
          </Button>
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
