"use client";

import { useId, useState } from "react";
import { ChevronDown, RefreshCw } from "lucide-react";
import clsx from "clsx";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  listSyncConflicts,
  resolveSyncConflict,
  type ResolveConflictPayload,
  type SyncConflict,
  type SyncConflictStatus,
} from "@/lib/api/connector-sync";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

const FILTERS: SyncConflictStatus[] = ["open", "resolved", "dismissed"];
const LIMIT = 50;

function ConflictDetails({ conflict }: { conflict: SyncConflict }) {
  const t = useTranslations("connectors.detail.conflicts");
  const resolvedAt = conflict.resolved_at;
  const details = Object.entries(conflict.conflict_detail).map(
    ([key, value]) => [key.replace(/_/g, " "), String(value)] as const,
  );
  if (conflict.resolution_strategy) {
    details.push([t("strategy"), conflict.resolution_strategy]);
  }
  return (
    <>
      {details.length === 0 ? (
        <p className="text-app-ink-muted">{t("noDetail")}</p>
      ) : (
        <dl className="space-y-1">
          {details.map(([label, value]) => (
            <div key={label} className="flex flex-wrap gap-x-3">
              <dt className="text-app-ink-subtle w-36 shrink-0">{label}</dt>
              <dd className="text-app-ink min-w-0 font-mono text-xs leading-5 break-all">
                <bdi>{value}</bdi>
              </dd>
            </div>
          ))}
        </dl>
      )}
      {resolvedAt ? (
        <p className="text-app-ink-muted mt-2">
          {t.rich("resolvedAt", {
            date: () => <RelativeDate value={resolvedAt} />,
          })}
        </p>
      ) : null}
    </>
  );
}

function ConflictRow({
  conflict,
  onResolved,
}: {
  conflict: SyncConflict;
  onResolved: () => void;
}) {
  const t = useTranslations("connectors.detail.conflicts");
  const [isOpen, setIsOpen] = useState(false);
  const panelId = useId();
  const { conflict_type: type, status } = conflict;
  const resolve = useMutation({
    mutationFn: (payload: ResolveConflictPayload) =>
      resolveSyncConflict(conflict.connection_id, conflict.id, payload),
    onSuccess: onResolved,
  });

  return (
    <li className="py-3 text-sm">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
        <button
          type="button"
          aria-expanded={isOpen}
          aria-controls={isOpen ? panelId : undefined}
          onClick={() => setIsOpen((open) => !open)}
          className="app-focus flex min-w-0 flex-1 basis-60 items-start gap-2 rounded text-start"
        >
          <ChevronDown
            aria-hidden="true"
            className={clsx(
              "text-app-ink-subtle mt-0.5 h-4 w-4 shrink-0 transition-transform",
              isOpen && "rotate-180",
            )}
          />
          <span className="min-w-0">
            <StatusText
              label={t.has(`types.${type}`) ? t(`types.${type}`) : type}
              tone={
                status === "open" && type === "permission_revoked"
                  ? "danger"
                  : status === "open"
                    ? "warning"
                    : "neutral"
              }
            />
            <span className="text-app-ink-muted block font-mono text-xs leading-5 break-all">
              <bdi>{conflict.provider_item_id}</bdi>
            </span>
            <span className="text-app-ink-subtle block">
              <RelativeDate value={conflict.created_at} />
              {status === "open" ? null : (
                <>
                  {", "}
                  <span>
                    {t.has(`statuses.${status}`)
                      ? t(`statuses.${status}`)
                      : status}
                  </span>
                </>
              )}
            </span>
          </span>
        </button>
        {status === "open" ? (
          <div className="flex shrink-0 gap-2">
            <Button
              size="sm"
              disabled={resolve.isPending}
              onClick={() =>
                resolve.mutate({
                  resolution: "resolved",
                  resolution_strategy: "acknowledge",
                })
              }
            >
              {t("resolve")}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={resolve.isPending}
              onClick={() => resolve.mutate({ resolution: "dismissed" })}
            >
              {t("dismiss")}
            </Button>
          </div>
        ) : null}
      </div>
      {isOpen ? (
        <div id={panelId} className="ms-6 mt-3">
          <ConflictDetails conflict={conflict} />
        </div>
      ) : null}
      {resolve.error ? (
        <p role="alert" className="text-app-danger mt-2">
          {getApiErrorMessage(resolve.error)}
        </p>
      ) : null}
    </li>
  );
}

/** Items whose state in the source no longer matches the index. */
export function ConnectorConflictPanel({
  connectionId,
}: {
  connectionId: string;
}) {
  const t = useTranslations("connectors.detail.conflicts");
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<SyncConflictStatus | undefined>("open");
  const query = useQuery({
    queryKey: queryKeys.connectorConflicts(connectionId, filter),
    queryFn: () => listSyncConflicts(connectionId, filter, LIMIT),
  });
  const conflicts = query.data?.items ?? [];
  const total = query.data?.total ?? 0;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <Field hideLabel label={t("label")}>
          <Select
            value={filter ?? ""}
            onChange={(event) =>
              setFilter(
                (event.target.value || undefined) as
                  | SyncConflictStatus
                  | undefined,
              )
            }
          >
            {FILTERS.map((status) => (
              <option key={status} value={status}>
                {t(`statuses.${status}`)}
              </option>
            ))}
            <option value="">{t("all")}</option>
          </Select>
        </Field>
        <IconButton
          label={t("refresh")}
          icon={<RefreshCw aria-hidden="true" className="h-4 w-4" />}
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        />
      </div>
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        isEmpty={conflicts.length === 0}
        emptyTitle={t("empty")}
      >
        <ul className="divide-app-border border-app-border divide-y border-y">
          {conflicts.map((conflict) => (
            <ConflictRow
              key={conflict.id}
              conflict={conflict}
              onResolved={() =>
                void queryClient.invalidateQueries({
                  queryKey: queryKeys.connectorConflictsRoot(connectionId),
                })
              }
            />
          ))}
        </ul>
        {total > conflicts.length ? (
          <p className="text-app-ink-muted text-sm">
            {t("showing", { shown: conflicts.length, total })}
          </p>
        ) : null}
      </SectionState>
    </div>
  );
}
