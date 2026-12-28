"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { When } from "@/components/admin/kit/When";
import { ConflictDrawer } from "@/components/admin/permissions/ConflictDrawer";
import {
  CONFLICT_STATUSES,
  SEVERITIES,
  SeverityText,
  conflictTypeName,
} from "@/components/admin/permissions/conflictWords";
import {
  RESOURCE_TYPES,
  useAccessWords,
} from "@/components/admin/permissions/permissionsShared";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlFilter } from "@/components/ui/use-url-state";
import {
  listConflicts,
  scanForConflicts,
  type ConflictEntry,
  type ConflictSeverity,
  type ConflictStatus,
} from "@/lib/api/conflicts";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";

const conflictId = (conflict: ConflictEntry) => conflict.id;

/** Rules that contradict each other, found by a scan. */
export function ConflictsTab({ canManage }: { canManage: boolean }) {
  const t = useTranslations("adminPermissions");
  const { resourceName } = useAccessWords();
  const queryClient = useQueryClient();
  const [severity, setSeverity] = useUrlFilter<ConflictSeverity>(
    "conflict_severity",
    SEVERITIES,
  );
  const [status, setStatus] = useUrlFilter<ConflictStatus>(
    "conflict_status",
    CONFLICT_STATUSES,
  );
  const [resourceType, setResourceType] = useUrlFilter<string>(
    "conflict_resource",
    RESOURCE_TYPES,
  );
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: queryKeys.adminPermissions.conflictList(
      severity ?? "",
      status ?? "",
      resourceType ?? "",
    ),
    queryFn: () =>
      listConflicts({
        severity: severity ?? undefined,
        status: status ?? undefined,
        resource_type: resourceType ?? undefined,
      }),
  });
  const scanMutation = useMutation({
    mutationFn: scanForConflicts,
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: queryKeys.adminPermissions.conflicts,
      }),
  });

  const columns = useMemo<TableColumn<ConflictEntry>[]>(
    () => [
      {
        id: "type",
        header: t("tabs.conflict"),
        cell: (conflict) => conflictTypeName(conflict.conflict_type),
      },
      {
        id: "who",
        header: t("rules.who"),
        cell: (conflict) => (
          <span className="break-all">{conflict.subject_value}</span>
        ),
      },
      {
        id: "resource",
        header: t("columns.resource"),
        cell: (conflict) => resourceName(conflict.resource_type),
      },
      {
        id: "severity",
        header: t("columns.severity"),
        cell: (conflict) => <SeverityText severity={conflict.severity} />,
      },
      {
        id: "status",
        header: t("columns.status"),
        cell: (conflict) => t(`conflictStatuses.${conflict.status}`),
      },
      {
        id: "detected",
        header: t("columns.detected"),
        cell: (conflict) => <When value={conflict.detected_at} />,
      },
    ],
    [resourceName, t],
  );

  if (isForbiddenError(error)) {
    return (
      <ForbiddenState
        title={t("tabs.conflicts")}
        description={t("errors.securityViewRequired")}
        requestId={extractRequestIdFromError(error)}
        backHref="/admin"
      />
    );
  }
  const items = data?.items ?? [];
  return (
    <div className="space-y-4">
      <p className="text-app-ink-muted max-w-2xl text-sm">
        {t("conflicts.description")}
      </p>
      {scanMutation.isSuccess ? (
        <Notice tone="success" onDismiss={() => scanMutation.reset()}>
          {t("conflicts.scanComplete", {
            detected: scanMutation.data.conflicts_detected,
            created: scanMutation.data.conflicts_created,
          })}
        </Notice>
      ) : null}
      {scanMutation.isError ? (
        <Notice tone="danger" onDismiss={() => scanMutation.reset()}>
          {getApiErrorMessage(scanMutation.error)}
        </Notice>
      ) : null}
      <AdminTable
        label={t("tabs.conflicts")}
        columns={columns}
        rows={items}
        rowId={conflictId}
        rowLabel={conflictId}
        onRowOpen={(conflict) => setSelectedId(conflict.id)}
        filters={[
          {
            id: "status",
            label: t("columns.status"),
            value: status,
            onChange: (value) => setStatus(value as ConflictStatus | null),
            options: CONFLICT_STATUSES.map((value) => ({
              value,
              label: t(`conflictStatuses.${value}`),
            })),
          },
          {
            id: "severity",
            label: t("columns.severity"),
            value: severity,
            onChange: (value) => setSeverity(value as ConflictSeverity | null),
            options: SEVERITIES.map((value) => ({
              value,
              label: t(`severities.${value}`),
            })),
          },
        ]}
        moreFilters={[
          {
            id: "resource",
            label: t("columns.resource"),
            value: resourceType,
            onChange: setResourceType,
            options: RESOURCE_TYPES.map((value) => ({
              value,
              label: resourceName(value),
            })),
          },
        ]}
        toolbarActions={
          canManage ? (
            <Button
              variant="primary"
              onClick={() => scanMutation.mutate()}
              loading={scanMutation.isPending}
            >
              {t("conflicts.runScan")}
            </Button>
          ) : null
        }
        isLoading={isLoading}
        error={error}
        onRetry={() => void refetch()}
        emptyTitle={t("conflicts.none")}
        emptyDescription={t("conflicts.noneHint")}
      />
      {data && data.total > items.length ? (
        <p className="text-app-ink-subtle text-sm">
          {t("showing", { count: items.length, total: data.total })}
        </p>
      ) : null}
      {selectedId ? (
        <ConflictDrawer
          conflictId={selectedId}
          onClose={() => setSelectedId(null)}
          canManage={canManage}
        />
      ) : null}
    </div>
  );
}
