"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { FieldForm } from "@/components/admin/metadata/FieldForm";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  deleteMetadataField,
  listMetadataFields,
  updateMetadataField,
  type MetadataFieldResponse,
} from "@/lib/api/metadata";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";
import { usePermissions } from "@/lib/use-permissions";

const fieldId = (field: MetadataFieldResponse) => field.field_id;
const fieldLabel = (field: MetadataFieldResponse) => field.display_name;

/** Fields people fill in to describe documents. */
export function AdminTaxonomyPage() {
  const { role } = usePermissions();
  if (role !== "owner" && role !== "admin") return <ForbiddenState />;
  return <MetadataFields />;
}

function MetadataFields() {
  const t = useTranslations("adminMetadata");
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<MetadataFieldResponse | "new" | null>(
    null,
  );
  const [deleting, setDeleting] = useState<MetadataFieldResponse | null>(null);
  const query = useQuery({
    queryKey: queryKeys.metadata.fields(true),
    queryFn: () => listMetadataFields(true),
  });
  const activeMutation = useMutation({
    mutationFn: (field: MetadataFieldResponse) =>
      updateMetadataField(field.field_id, { is_active: !field.is_active }),
    onSuccess: () =>
      invalidateAfterMutation(queryClient, "metadata.field.update"),
  });
  const deleteMutation = useMutation({
    mutationFn: deleteMetadataField,
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "metadata.field.delete");
      setDeleting(null);
    },
  });

  const columns = useMemo<TableColumn<MetadataFieldResponse>[]>(
    () => [
      {
        id: "label",
        header: t("fields.label"),
        cell: (field) => (
          <>
            <span className="block break-words">{field.display_name}</span>
            {field.description ? (
              <span className="text-app-ink-subtle block text-[13px] font-normal break-words">
                {field.description}
              </span>
            ) : null}
          </>
        ),
        sortValue: fieldLabel,
      },
      {
        id: "type",
        header: t("fields.type"),
        cell: (field) => t(`types.${field.field_type}`),
      },
      {
        id: "required",
        header: t("fields.required"),
        cell: (field) => t(field.is_required ? "yes" : "no"),
      },
      {
        id: "filterable",
        header: t("fields.filterable"),
        cell: (field) => t(field.is_filterable ? "yes" : "no"),
      },
      {
        id: "status",
        header: t("fields.status"),
        cell: (field) => t(field.is_active ? "active" : "inactive"),
        sortValue: (field) => Number(!field.is_active),
      },
      {
        id: "name",
        header: t("fields.name"),
        cell: (field) => <span className="break-all">{field.name}</span>,
        defaultHidden: true,
      },
    ],
    [t],
  );

  return (
    <AdminPage
      page="metadata"
      actions={
        <Button variant="primary" onClick={() => setEditing("new")}>
          {t("add")}
        </Button>
      }
    >
      {activeMutation.isError ? (
        <Notice tone="danger" onDismiss={() => activeMutation.reset()}>
          {getApiErrorMessage(activeMutation.error)}
        </Notice>
      ) : null}
      <AdminTable
        label={t("label")}
        columns={columns}
        rows={query.data?.items ?? []}
        rowId={fieldId}
        rowLabel={fieldLabel}
        onRowOpen={setEditing}
        rowActions={(field) => [
          { label: t("edit"), onSelect: () => setEditing(field) },
          {
            label: t(field.is_active ? "turnOff" : "turnOn"),
            onSelect: () => activeMutation.mutate(field),
          },
          {
            label: t("delete"),
            danger: true,
            onSelect: () => {
              deleteMutation.reset();
              setDeleting(field);
            },
          },
        ]}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("empty")}
        emptyDescription={t("emptyHint")}
      />
      {editing ? (
        <FieldForm
          field={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
      {deleting ? (
        <ConfirmDialog
          open
          title={t("deleteDialog.title", { name: deleting.display_name })}
          description={t("deleteDialog.description")}
          confirmLabel={t("delete")}
          typeToConfirm={deleting.name}
          pending={deleteMutation.isPending}
          error={
            deleteMutation.isError
              ? getApiErrorMessage(deleteMutation.error)
              : null
          }
          onConfirm={() => deleteMutation.mutate(deleting.field_id)}
          onClose={() => setDeleting(null)}
        />
      ) : null}
    </AdminPage>
  );
}
