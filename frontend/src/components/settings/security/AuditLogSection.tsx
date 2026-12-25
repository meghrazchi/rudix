"use client";

import { ClipboardList } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  getSecurityCapabilities,
  getRecentAuditEvents,
} from "@/lib/api/security";
import { queryKeys } from "@/lib/api/query";
import {
  SectionHeader,
  DeploymentControlledBadge,
  AuditEventPreview,
} from "@/components/settings/security/securityShared";

export function AuditLogSection({
  capabilities,
  isAdmin,
  auditPageUrl,
  auditExportUrl,
}: {
  capabilities: ReturnType<typeof getSecurityCapabilities>;
  isAdmin: boolean;
  auditPageUrl: string | null;
  auditExportUrl: string | null;
}) {
  const t = useTranslations("settings.security");

  const auditQuery = useQuery({
    queryKey: queryKeys.securityAudit,
    queryFn: getRecentAuditEvents,
    enabled: capabilities.auditEnabled && isAdmin,
    retry: false,
  });

  const events = auditQuery.data ?? [];

  return (
    <section
      className="border-app-border bg-app-surface rounded-lg border p-6"
      aria-label="Audit log section"
    >
      <SectionHeader
        icon={ClipboardList}
        title={t("audit.title")}
        badge={
          !capabilities.auditEnabled && (
            <DeploymentControlledBadge label={t("deploymentControlled")} />
          )
        }
      />

      {!isAdmin ? (
        <p className="text-app-ink-muted text-sm">{t("audit.restricted")}</p>
      ) : !capabilities.auditEnabled ? (
        <p className="text-app-ink-muted text-sm">{t("audit.unavailable")}</p>
      ) : auditQuery.isLoading ? (
        <LoadingState compact title={t("audit.loading")} />
      ) : auditQuery.isError ? (
        <ErrorState
          compact
          error={auditQuery.error}
          description={getApiErrorMessage(auditQuery.error)}
          onRetry={() => {
            void auditQuery.refetch();
          }}
        />
      ) : (
        <div className="space-y-2">
          {events.length === 0 ? (
            <p className="text-app-ink-muted text-sm">{t("audit.noEvents")}</p>
          ) : (
            events.map((event) => (
              <AuditEventPreview key={event.id} event={event} />
            ))
          )}
        </div>
      )}

      <div className="mt-4 flex flex-wrap gap-2">
        {auditPageUrl && (
          <a
            href={auditPageUrl}
            className="border-app-border text-app-accent hover:bg-app-subtle inline-flex rounded-lg border px-4 py-2 text-sm font-semibold transition-colors"
          >
            {t("audit.openAuditLogs")}
          </a>
        )}
        {auditExportUrl && isAdmin && (
          <a
            href={auditExportUrl}
            className="border-app-border text-app-ink hover:bg-app-subtle inline-flex rounded-lg border px-4 py-2 text-sm font-semibold transition-colors"
          >
            {t("audit.exportLog")}
          </a>
        )}
        {!auditPageUrl && !auditExportUrl && (
          <span className="text-app-ink-muted text-[13px]">
            {t("audit.noLinks")}
          </span>
        )}
      </div>
      <p className="text-app-ink-muted mt-3 text-[13px]">
        {t("audit.retention")}
      </p>
    </section>
  );
}
