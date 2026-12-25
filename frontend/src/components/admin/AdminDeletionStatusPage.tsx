"use client";

import { Button } from "@/components/ui/Button";
import { useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  listAdminDocumentDeletion,
  retryDeleteDocument,
  type AdminDocumentDeletionItem,
} from "@/lib/api/documents";
import type { DocumentStatus } from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

const PAGE_LIMIT = 50;

function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  try {
    return new Date(value).toLocaleString();
  } catch {
    return value;
  }
}

function statusBadgeClass(status: DocumentStatus): string {
  if (status === "delete_requested") {
    return "bg-app-danger-soft text-app-danger";
  }
  if (status === "deleting") {
    return "bg-app-muted text-app-ink";
  }
  if (status === "retained_by_policy") {
    return "bg-app-warning-soft text-app-warning";
  }
  if (status === "failed") {
    return "bg-app-danger-soft text-app-danger";
  }
  return "bg-app-muted text-app-ink-muted";
}

function isRetryable(item: AdminDocumentDeletionItem): boolean {
  return (
    item.status === "delete_requested" ||
    item.status === "deleting" ||
    item.status === "failed"
  );
}

type DeletionStatusSummary = {
  delete_requested: number;
  deleting: number;
  retained_by_policy: number;
  failed: number;
};

export function AdminDeletionStatusPage() {
  const t = useTranslations("adminDocumentDeletion");
  const { state } = useAuthSession();
  const queryClient = useQueryClient();

  const [offset, setOffset] = useState(0);
  const [includeFailed, setIncludeFailed] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [feedbackRequestId, setFeedbackRequestId] = useState<string | null>(
    null,
  );
  const [retryingId, setRetryingId] = useState<string | null>(null);

  const canView = canViewAdminUsage(state.session?.role);

  const queryOpts = {
    include_failed: includeFailed,
    limit: PAGE_LIMIT,
    offset,
  };

  // Under `documents`, so `documents.changed` events refetch it (R07-07).
  const listInterval = useRealtimeAwareInterval(8_000);
  const listQuery = useQuery({
    queryKey: [
      ...queryKeys.documents.all,
      "admin-deletion",
      queryOpts,
    ] as const,
    queryFn: () => listAdminDocumentDeletion(queryOpts),
    enabled: canView,
    refetchInterval: listInterval,
    refetchIntervalInBackground: false,
  });

  const retryMutation = useMutation({
    mutationFn: (documentId: string) => retryDeleteDocument(documentId),
    onSuccess: async (result) => {
      setFeedback(
        t("feedback.retryQueued", {
          documentId: result.document_id,
          status: t(`statuses.${result.status}`),
        }),
      );
      setFeedbackRequestId(null);
      setRetryingId(null);
      await queryClient.invalidateQueries({
        queryKey: [...queryKeys.documents.all, "admin-deletion"],
      });
    },
    onError: (error) => {
      setFeedback(getApiErrorMessage(error));
      setFeedbackRequestId(extractRequestIdFromError(error));
      setRetryingId(null);
    },
  });

  const items = listQuery.data?.items ?? [];
  const total = listQuery.data?.total ?? 0;

  const summary = items.reduce<DeletionStatusSummary>(
    (acc, item) => {
      const key = item.status as keyof DeletionStatusSummary;
      if (key in acc) acc[key] += 1;
      return acc;
    },
    { delete_requested: 0, deleting: 0, retained_by_policy: 0, failed: 0 },
  );

  const listForbidden = isForbiddenError(listQuery.error);
  const canGoPrev = offset > 0;
  const canGoNext = total > offset + PAGE_LIMIT;

  if (!canView) {
    return (
      <ForbiddenState
        title={t("access.adminRequired")}
        description={t("access.adminRequiredDescription")}
      />
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h1 className="text-app-ink text-xl font-semibold">
            {t("header.title")}
          </h1>
          <p className="text-app-ink-muted mt-1 text-sm">
            {t("header.description")}
          </p>
        </div>
        <Button href="/documents" size="sm">
          {t("actions.allDocuments")}
        </Button>
      </div>

      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        {(
          [
            {
              key: "delete_requested",
              label: t("statuses.delete_requested"),
              color: "text-app-danger",
            },
            {
              key: "deleting",
              label: t("statuses.deleting"),
              color: "text-app-ink",
            },
            {
              key: "retained_by_policy",
              label: t("statuses.retained_by_policy"),
              color: "text-app-warning",
            },
            {
              key: "failed",
              label: t("statuses.failed"),
              color: "text-app-danger",
            },
          ] as const
        ).map(({ key, label, color }) => (
          <div
            key={key}
            className="border-app-border bg-app-surface rounded-lg border p-4"
          >
            <p className="text-app-ink-muted text-[13px] font-semibold">
              {label}
            </p>
            <p className={`mt-1 text-2xl font-bold ${color}`}>
              {summary[key as keyof DeletionStatusSummary]}
            </p>
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between gap-3">
        <label className="text-app-ink-muted flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={includeFailed}
            onChange={(e) => {
              setIncludeFailed(e.target.checked);
              setOffset(0);
            }}
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
          />
          {t("filters.includeFailed")}
        </label>
        {feedback ? (
          <p
            role="status"
            className="border-app-border bg-app-subtle text-app-ink rounded-lg border px-3 py-1.5 text-sm"
          >
            {feedback}
            {feedbackRequestId
              ? ` (${t("fields.trace")}: ${feedbackRequestId})`
              : ""}
          </p>
        ) : null}
      </div>

      {listQuery.isLoading ? (
        <LoadingState title={t("states.loading")} />
      ) : null}

      {listQuery.isError && listForbidden ? (
        <ForbiddenState
          compact
          title={t("access.denied")}
          description={t("access.deniedDescription")}
          requestId={extractRequestIdFromError(listQuery.error)}
        />
      ) : null}

      {listQuery.isError && !listForbidden ? (
        <ErrorState
          error={listQuery.error}
          description={getApiErrorMessage(listQuery.error)}
          onRetry={() => void listQuery.refetch()}
        />
      ) : null}

      {!listQuery.isLoading && !listQuery.isError && items.length === 0 ? (
        <EmptyState
          title={t("states.emptyTitle")}
          description={t("states.emptyDescription")}
        />
      ) : null}

      {!listQuery.isLoading && !listQuery.isError && items.length > 0 ? (
        <div className="border-app-border overflow-hidden rounded-lg border">
          <div className="overflow-x-auto">
            <table className="bg-app-surface min-w-full border-collapse text-start text-sm">
              <thead className="border-app-border bg-app-surface border-b">
                <tr className="text-app-ink-muted text-[13px] font-semibold">
                  <th className="px-4 py-3">{t("fields.filename")}</th>
                  <th className="px-4 py-3">{t("fields.type")}</th>
                  <th className="px-4 py-3">{t("fields.status")}</th>
                  <th className="px-4 py-3">{t("fields.requestedAt")}</th>
                  <th className="px-4 py-3">{t("fields.holdError")}</th>
                  <th className="px-4 py-3 text-end">{t("fields.actions")}</th>
                </tr>
              </thead>
              <tbody className="divide-app-border divide-y">
                {items.map((item) => (
                  <tr
                    key={item.document_id}
                    className="hover:bg-app-subtle align-top"
                  >
                    <td className="px-4 py-3">
                      <p className="text-app-ink font-semibold">
                        {item.filename}
                      </p>
                      <p className="text-app-ink-muted text-[13px]">
                        {item.document_id}
                      </p>
                    </td>
                    <td className="text-app-ink-muted px-4 py-3 text-[13px] font-medium">
                      {item.file_type}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`inline-block rounded-full px-2 py-1 text-xs font-bold tracking-wide uppercase ${statusBadgeClass(item.status)}`}
                      >
                        {t(`statuses.${item.status}`)}
                      </span>
                    </td>
                    <td className="text-app-ink-muted px-4 py-3 text-[13px]">
                      {formatDate(item.deletion_requested_at)}
                    </td>
                    <td className="max-w-xs px-4 py-3">
                      {item.deletion_hold_reason ? (
                        <p className="text-app-warning text-[13px]">
                          {item.deletion_hold_reason}
                        </p>
                      ) : null}
                      {item.error_message ? (
                        <p className="text-app-danger text-[13px] break-all">
                          {item.error_message}
                        </p>
                      ) : null}
                    </td>
                    <td className="px-4 py-3 text-end">
                      {isRetryable(item) ? (
                        <Button
                          disabled={
                            retryMutation.isPending &&
                            retryingId === item.document_id
                          }
                          onClick={() => {
                            setRetryingId(item.document_id);
                            setFeedback(null);
                            retryMutation.mutate(item.document_id);
                          }}
                          variant="primary"
                          size="sm"
                        >
                          <span className="material-symbols-outlined text-[14px]">
                            refresh
                          </span>
                          {t("actions.retry")}
                        </Button>
                      ) : (
                        <span className="text-app-ink-subtle text-[13px]">
                          —
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="border-app-border bg-app-surface flex items-center justify-between gap-3 border-t px-4 py-3">
            <Button
              disabled={!canGoPrev}
              onClick={() => setOffset((o) => Math.max(0, o - PAGE_LIMIT))}
              size="sm"
            >
              <span className="material-symbols-outlined text-[18px] rtl:rotate-180">
                chevron_left
              </span>
              {t("actions.previous")}
            </Button>
            <p className="text-app-ink-muted text-sm">
              {t("pagination.range", {
                start: offset + 1,
                end: Math.min(offset + PAGE_LIMIT, total),
                total,
              })}
            </p>
            <Button
              disabled={!canGoNext}
              onClick={() => setOffset((o) => o + PAGE_LIMIT)}
              size="sm"
            >
              {t("actions.next")}
              <span className="material-symbols-outlined text-[18px] rtl:rotate-180">
                chevron_right
              </span>
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
