"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { Section } from "@/components/admin/insights/Section";
import { usePeople } from "@/components/admin/insights/use-people";
import { ExceptionDialog } from "@/components/admin/quotas/ExceptionDialog";
import { useQuotaLabels } from "@/components/admin/quotas/use-quota-labels";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import type { SupportedLocale } from "@/i18n/routing";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  deleteQuotaOverride,
  listQuotaOverrides,
  type QuotaOverride,
} from "@/lib/api/quotas";
import { formatDateTime } from "@/lib/i18n-format";

/** Limits that differ for a while or for one person; owners change them. */
export function Exceptions({ canEdit }: { canEdit: boolean }) {
  const t = useTranslations("adminQuotas");
  const locale = useLocale() as SupportedLocale;
  const { nameOf: personName } = usePeople();
  const { nameOf, amount } = useQuotaLabels();
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<QuotaOverride | null>(null);
  const list = useQuery({
    queryKey: queryKeys.quotas.overrides(),
    queryFn: () => listQuotaOverrides({ limit: 50 }),
  });
  const remove = useMutation({
    mutationFn: (id: string) => deleteQuotaOverride(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.quotas.all });
      setRemoving(null);
    },
  });
  const columns: TableColumn<QuotaOverride>[] = [
    {
      id: "name",
      header: t("fields.quotaType"),
      cell: (row) => nameOf(row.quota_type),
    },
    {
      id: "who",
      header: t("fields.target"),
      cell: (row) =>
        row.target_user_id
          ? personName(row.target_user_id)
          : t("values.orgWide"),
    },
    {
      id: "limit",
      header: t("fields.hardLimit"),
      align: "end",
      cell: (row) =>
        row.hard_limit_override === null
          ? t("values.noLimit")
          : amount(row.quota_type, row.hard_limit_override),
    },
    {
      id: "until",
      header: t("fields.expires"),
      cell: (row) =>
        row.expires_at
          ? formatDateTime(row.expires_at, locale)
          : t("values.never"),
    },
    { id: "reason", header: t("fields.reason"), cell: (row) => row.reason },
  ];
  if (canEdit) {
    columns.push({
      id: "remove",
      header: t("fields.actions"),
      align: "end",
      cell: (row) => (
        <Button
          size="sm"
          variant="ghost"
          aria-label={t("actions.removeOf", { name: nameOf(row.quota_type) })}
          onClick={() => setRemoving(row)}
        >
          {t("actions.delete")}
        </Button>
      ),
    });
  }

  return (
    <Section
      title={t("overrides.title")}
      description={t(canEdit ? "overrides.hint" : "overrides.ownersOnly")}
      actions={
        canEdit ? (
          <Button variant="primary" onClick={() => setAdding(true)}>
            {t("actions.addOverride")}
          </Button>
        ) : null
      }
    >
      <DataTable
        label={t("overrides.title")}
        columns={columns}
        rows={list.data?.items ?? []}
        rowId={(row) => row.override_id}
        isLoading={list.isPending}
        error={list.error}
        onRetry={() => void list.refetch()}
        emptyTitle={t("overrides.empty")}
        emptyDescription={t("overrides.emptyHint")}
      />
      {adding ? <ExceptionDialog onClose={() => setAdding(false)} /> : null}
      {removing ? (
        <ConfirmDialog
          open
          title={t("delete.title")}
          description={t("delete.description")}
          confirmLabel={t("actions.delete")}
          pending={remove.isPending}
          error={remove.error ? getApiErrorMessage(remove.error) : null}
          onConfirm={() => remove.mutate(removing.override_id)}
          onClose={() => {
            remove.reset();
            setRemoving(null);
          }}
        />
      ) : null}
    </Section>
  );
}
