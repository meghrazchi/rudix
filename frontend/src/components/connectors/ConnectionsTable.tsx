"use client";

import { useState } from "react";
import { ArrowRight, MoreHorizontal, Trash2 } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import Link from "next/link";

import {
  SOURCE_TONE,
  SourceMark,
  sourceStatus,
  type SourceStatus,
} from "@/components/connectors/source-status";
import { MenuItem } from "@/components/documents/MenuItem";
import {
  FROM_LG,
  FROM_SM,
  PlainCell,
  PlainTable,
} from "@/components/documents/PlainTable";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Popover } from "@/components/ui/Popover";
import type { ConnectorConnectionSummary } from "@/lib/api/connectors";

const STATUS_KEY: Record<SourceStatus, "active" | "error" | "paused"> = {
  ready: "active",
  attention: "error",
  paused: "paused",
};

/** The connected sources: name, status, documents, last sync, menu. */
export function ConnectionsTable({
  connections,
  isDeleting,
  onDelete,
}: {
  connections: ConnectorConnectionSummary[];
  isDeleting: boolean;
  onDelete: (connectionId: string) => void;
}) {
  const t = useTranslations("connectors.page");
  const locale = useLocale();
  const [toDelete, setToDelete] = useState<ConnectorConnectionSummary | null>(
    null,
  );

  return (
    <>
      <PlainTable
        label={t("table.sectionTitle")}
        columns={[
          { label: t("table.headerSource") },
          { label: t("table.headerStatus"), className: FROM_SM },
          {
            label: t("table.headerItemsIndexed"),
            className: `${FROM_LG} text-end!`,
          },
          { label: t("table.headerLastSync"), className: FROM_SM },
          {
            label: t("table.headerActions"),
            srOnly: true,
            className: "w-12",
          },
        ]}
      >
        {connections.map((connection) => {
          const status = sourceStatus(connection);
          const statusText = (
            <StatusText
              label={t(`status.${STATUS_KEY[status]}`)}
              tone={SOURCE_TONE[status]}
            />
          );
          return (
            <tr key={connection.id}>
              <PlainCell>
                <div className="flex items-start gap-3">
                  <SourceMark name={connection.provider.display_name} />
                  <div className="min-w-0">
                    <Link
                      href={`/connectors/${connection.id}`}
                      className="app-focus text-app-ink rounded font-medium break-words hover:underline"
                    >
                      <bdi>{connection.display_name}</bdi>
                    </Link>
                    <p className="break-words">
                      {connection.provider.display_name}
                      {connection.external_account_id ? (
                        <>
                          {", "}
                          {t("table.account", {
                            id: connection.external_account_id,
                          })}
                        </>
                      ) : null}
                    </p>
                    <div className="mt-1 sm:hidden">{statusText}</div>
                  </div>
                </div>
              </PlainCell>
              <PlainCell className={FROM_SM}>
                {statusText}
                {connection.error_message ? (
                  <p className="mt-0.5 max-w-xs text-xs break-words">
                    {connection.error_message}
                  </p>
                ) : null}
              </PlainCell>
              <PlainCell className={`${FROM_LG} text-end tabular-nums`}>
                {connection.indexed_document_count.toLocaleString(locale)}
              </PlainCell>
              <PlainCell className={FROM_SM}>
                {connection.last_sync_at ? (
                  <RelativeDate value={connection.last_sync_at} />
                ) : (
                  t("table.lastSyncNever")
                )}
              </PlainCell>
              <PlainCell className="px-2! py-2!">
                <Popover
                  floating
                  size="sm"
                  label={t("table.menu", { name: connection.display_name })}
                  icon={
                    <MoreHorizontal aria-hidden="true" className="h-4 w-4" />
                  }
                >
                  {(close) => (
                    <div className="w-52 p-1">
                      <MenuItem
                        icon={
                          <ArrowRight
                            aria-hidden="true"
                            className="rtl-mirror"
                          />
                        }
                        label={t("table.titleViewDetails")}
                        href={`/connectors/${connection.id}`}
                      />
                      <MenuItem
                        danger
                        icon={<Trash2 aria-hidden="true" />}
                        label={t("table.deleteAction")}
                        disabled={isDeleting}
                        onClick={() => {
                          close();
                          setToDelete(connection);
                        }}
                      />
                    </div>
                  )}
                </Popover>
              </PlainCell>
            </tr>
          );
        })}
      </PlainTable>
      {toDelete ? (
        <ConfirmDialog
          open
          title={t("table.deleteAction")}
          description={t("table.deleteConfirm", {
            name: toDelete.display_name,
          })}
          confirmLabel={t("table.deleteAction")}
          onClose={() => setToDelete(null)}
          onConfirm={() => {
            setToDelete(null);
            onDelete(toDelete.id);
          }}
        />
      ) : null}
    </>
  );
}
