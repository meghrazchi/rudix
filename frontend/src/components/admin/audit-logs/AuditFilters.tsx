"use client";

import { Button } from "@/components/ui/Button";
import { Input, Select } from "@/components/ui/Input";
import {
  DASHBOARD_RANGE_PRESETS,
  type DashboardRangePreset,
} from "@/lib/dashboard";
import { type AppliedFilters } from "@/components/admin/audit-logs/auditShared";
import { useAuditLogsController } from "@/components/admin/audit-logs/useAuditLogsController";

export function AuditFilters({
  ctl,
}: {
  ctl: ReturnType<typeof useAuditLogsController>;
}) {
  const {
    t,
    rangePreset,
    setRangePreset,
    organizationIdInput,
    setOrganizationIdInput,
    actorInput,
    setActorInput,
    actionInput,
    setActionInput,
    entityInput,
    setEntityInput,
    resourceIdInput,
    setResourceIdInput,
    documentIdInput,
    setDocumentIdInput,
    collectionIdInput,
    setCollectionIdInput,
    ipAddressInput,
    setIpAddressInput,
    sessionIdInput,
    setSessionIdInput,
    requestIdInput,
    setRequestIdInput,
    resultFilterInput,
    setResultFilterInput,
    severityInput,
    setSeverityInput,
    searchInput,
    setSearchInput,
    showAdvancedFilters,
    setShowAdvancedFilters,
    setOffset,
    applyFilters,
    clearFilters,
  } = ctl;

  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-4">
      <form className="space-y-3" onSubmit={applyFilters}>
        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-[240px] flex-1 space-y-1">
            <span className="text-app-ink-muted block text-[13px] font-semibold">
              {t("searchActor")}
            </span>
            <Input
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
              placeholder={t("searchPlaceholder")}
            />
          </label>

          <label className="w-[190px] space-y-1">
            <span className="text-app-ink-muted block text-[13px] font-semibold">
              {t("dateRange")}
            </span>
            <Select
              value={rangePreset}
              onChange={(event) => {
                setOffset(0);
                setRangePreset(event.target.value as DashboardRangePreset);
              }}
            >
              {DASHBOARD_RANGE_PRESETS.map((option) => (
                <option key={option.value} value={option.value}>
                  {t(`ranges.${option.value}`)}
                </option>
              ))}
            </Select>
          </label>

          <label className="w-[190px] space-y-1">
            <span className="text-app-ink-muted block text-[13px] font-semibold">
              {t("actionType")}
            </span>
            <Select
              value={actionInput}
              onChange={(event) => setActionInput(event.target.value)}
            >
              <option value="">{t("allActions")}</option>
              <option value="auth.login.succeeded">{t("login")}</option>
              <option value="document.upload.accepted">{t("upload")}</option>
              <option value="collection.policy.updated">
                {t("policyChange")}
              </option>
              <option value="chat.query.completed">{t("chatQuery")}</option>
            </Select>
          </label>

          <label className="w-[170px] space-y-1">
            <span className="text-app-ink-muted block text-[13px] font-semibold">
              {t("severity")}
            </span>
            <Select
              value={severityInput}
              onChange={(event) => setSeverityInput(event.target.value)}
            >
              <option value="">{t("allLevels")}</option>
              <option value="info">{t("info")}</option>
              <option value="warning">{t("warning")}</option>
              <option value="critical">{t("critical")}</option>
            </Select>
          </label>

          <Button onClick={() => setShowAdvancedFilters((current) => !current)}>
            {showAdvancedFilters ? t("hideAdvanced") : t("advancedFilters")}
          </Button>
          <Button type="submit" variant="primary">
            {t("applyFilters")}
          </Button>
          <button
            type="button"
            onClick={clearFilters}
            className="app-focus text-app-accent h-10 rounded px-2 text-sm font-semibold hover:underline"
          >
            {t("clearFilters")}
          </button>
        </div>

        {showAdvancedFilters ? (
          <div className="border-app-border grid gap-3 border-t pt-3 sm:grid-cols-2 xl:grid-cols-4">
            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("organization")}
              <Input
                value={organizationIdInput}
                onChange={(event) => setOrganizationIdInput(event.target.value)}
                placeholder={t("organizationPlaceholder")}
              />
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("actor")}
              <Input
                value={actorInput}
                onChange={(event) => setActorInput(event.target.value)}
                placeholder={t("actorPlaceholder")}
              />
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("result")}
              <Select
                aria-label={t("result")}
                value={resultFilterInput}
                onChange={(event) =>
                  setResultFilterInput(
                    event.target.value as AppliedFilters["result"],
                  )
                }
              >
                <option value="all">{t("allResults")}</option>
                <option value="success">{t("success")}</option>
                <option value="failure">{t("failure")}</option>
                <option value="unknown">{t("unknown")}</option>
              </Select>
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("entity")}
              <Input
                value={entityInput}
                onChange={(event) => setEntityInput(event.target.value)}
                placeholder={t("entityPlaceholder")}
              />
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("resourceId")}
              <Input
                value={resourceIdInput}
                onChange={(event) => setResourceIdInput(event.target.value)}
                placeholder={t("resourcePlaceholder")}
              />
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("documentId")}
              <Input
                value={documentIdInput}
                onChange={(event) => setDocumentIdInput(event.target.value)}
                placeholder={t("documentPlaceholder")}
              />
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("collectionId")}
              <Input
                value={collectionIdInput}
                onChange={(event) => setCollectionIdInput(event.target.value)}
                placeholder={t("collectionPlaceholder")}
              />
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("ipAddress")}
              <Input
                value={ipAddressInput}
                onChange={(event) => setIpAddressInput(event.target.value)}
                placeholder={t("ipPlaceholder")}
              />
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("sessionId")}
              <Input
                value={sessionIdInput}
                onChange={(event) => setSessionIdInput(event.target.value)}
                placeholder={t("sessionPlaceholder")}
              />
            </label>

            <label className="text-app-ink-muted grid gap-1 text-[13px] font-semibold">
              {t("requestId")}
              <Input
                value={requestIdInput}
                onChange={(event) => setRequestIdInput(event.target.value)}
                placeholder={t("requestPlaceholder")}
              />
            </label>
          </div>
        ) : null}
      </form>
    </section>
  );
}
