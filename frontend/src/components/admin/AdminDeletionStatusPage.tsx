"use client";

import { useMemo } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText, type StateTone } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { wordFor } from "@/components/admin/kit/words";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Checkbox } from "@/components/ui/Checkbox";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlFilter, useUrlPage } from "@/components/ui/use-url-state";
import {
  listAdminDocumentDeletion,
  retryDeleteDocument,
  type AdminDocumentDeletionItem,
} from "@/lib/api/documents";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError } from "@/lib/forbidden";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { useAuthSession } from "@/lib/use-auth-session";

const PAGE_SIZE = 50;
const STATUSES = [
  "delete_requested",
  "deleting",
  "retained_by_policy",
  "failed",
];
const RETRYABLE = new Set(["delete_requested", "deleting", "failed"]);
const TONE: Record<string, StateTone> = {
  failed: "danger",
  retained_by_policy: "warning",
};
const itemId = (item: AdminDocumentDeletionItem) => item.document_id;
const itemName = (item: AdminDocumentDeletionItem) => item.filename;

export function AdminDeletionStatusPage() {
  const t = useTranslations("adminDocumentDeletion");
  const { state } = useAuthSession();
  if (!canViewAdminUsage(state.session?.role)) {
    return (
      <ForbiddenState
        title={t("access.adminRequired")}
        description={t("access.adminRequiredDescription")}
      />
    );
  }
  return <Deletions />;
}

function Deletions() {
  const t = useTranslations("adminDocumentDeletion");
  const queryClient = useQueryClient();
  const [page, setPage] = useUrlPage("deletion_page");
  const [failed, setFailed] = useUrlFilter<string>("failed", ["shown"]);
  const includeFailed = failed !== null;
  const query = {
    include_failed: includeFailed,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  // Under `documents`, so `documents.changed` events refetch it (R07-07).
  const refetchInterval = useRealtimeAwareInterval(8_000);
  const listQuery = useQuery({
    queryKey: [...queryKeys.documents.all, "admin-deletion", query] as const,
    queryFn: () => listAdminDocumentDeletion(query),
    refetchInterval,
    refetchIntervalInBackground: false,
  });
  const retryMutation = useMutation({
    mutationFn: (item: AdminDocumentDeletionItem) =>
      retryDeleteDocument(item.document_id),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: [...queryKeys.documents.all, "admin-deletion"],
      }),
  });

  const columns = useMemo<TableColumn<AdminDocumentDeletionItem>[]>(
    () => [
      {
        id: "name",
        header: t("fields.filename"),
        cell: (item) => <span className="break-words">{item.filename}</span>,
      },
      {
        id: "status",
        header: t("fields.status"),
        cell: (item) => (
          <StateText
            tone={TONE[item.status]}
            label={wordFor(STATUSES, item.status, (known) =>
              t(`statuses.${known}`),
            )}
          />
        ),
      },
      {
        id: "reason",
        header: t("fields.holdError"),
        cell: (item) => (
          <span className="break-words">
            {[item.deletion_hold_reason, item.error_message]
              .filter(Boolean)
              .join(" · ") || "-"}
          </span>
        ),
      },
      {
        id: "requested",
        header: t("fields.requestedAt"),
        cell: (item) => <When value={item.deletion_requested_at} />,
      },
      {
        id: "type",
        header: t("fields.type"),
        cell: (item) => item.file_type,
        defaultHidden: true,
      },
      {
        id: "id",
        header: t("fields.id"),
        cell: (item) => <span className="break-all">{item.document_id}</span>,
        defaultHidden: true,
      },
    ],
    [t],
  );

  const requestId = extractRequestIdFromError(retryMutation.error);
  return (
    <TabPage description={t("header.description")}>
      {retryMutation.isError ? (
        <Notice tone="danger" onDismiss={() => retryMutation.reset()}>
          {getApiErrorMessage(retryMutation.error)}
          {requestId ? ` (${t("fields.trace")}: ${requestId})` : null}
        </Notice>
      ) : retryMutation.isSuccess ? (
        <Notice tone="success" onDismiss={() => retryMutation.reset()}>
          {t("feedback.retryQueued", {
            name: retryMutation.variables.filename,
          })}
        </Notice>
      ) : null}
      <Checkbox
        label={t("filters.includeFailed")}
        checked={includeFailed}
        onChange={(event) => {
          setFailed(event.target.checked ? "shown" : null);
          setPage(1);
        }}
      />
      <AdminTable
        label={t("header.title")}
        columns={columns}
        rows={listQuery.data?.items ?? []}
        rowId={itemId}
        rowLabel={itemName}
        rowActions={(item) =>
          RETRYABLE.has(item.status)
            ? [
                {
                  label: t("actions.retry"),
                  disabled: retryMutation.isPending,
                  onSelect: () => retryMutation.mutate(item),
                },
              ]
            : []
        }
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: listQuery.data?.total ?? 0,
          onPageChange: setPage,
        }}
        isLoading={listQuery.isLoading}
        error={listQuery.error}
        onRetry={() => void listQuery.refetch()}
        emptyTitle={t("states.emptyTitle")}
        emptyDescription={t("states.emptyDescription")}
      />
    </TabPage>
  );
}
