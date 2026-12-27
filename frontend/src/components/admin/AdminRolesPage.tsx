"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { PermissionChecklist } from "@/components/admin/roles/PermissionChecklist";
import { useBuiltInRoleTexts } from "@/components/admin/roles/use-built-in-role-texts";
import {
  QUERY_ROLES,
  RoleFormDrawer,
} from "@/components/admin/roles/RoleFormDrawer";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Drawer } from "@/components/ui/Overlay";
import type { TableColumn } from "@/components/ui/table/types";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  deleteCustomRole,
  listPermissions,
  listRoles,
  type CustomRole,
} from "@/lib/api/roles";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { usePermissions } from "@/lib/use-permissions";

const QUERY_PERMISSIONS = ["admin", "permissions", "catalog"] as const;

/** A built-in or custom role as a table row. */
type RoleRow = {
  id: string;
  name: string;
  description: string | null;
  permissions: string[];
  custom: CustomRole | null;
};
const roleId = (role: RoleRow) => role.id;
const roleName = (role: RoleRow) => role.name;

type Panel =
  | { kind: "form"; role: CustomRole | null }
  | { kind: "view"; role: RoleRow };

export function AdminRolesPage() {
  const t = useTranslations("adminRoles");
  const inOwnLanguage = useBuiltInRoleTexts();
  const { hasPermission } = usePermissions();
  const canView = hasPermission("roles:view");
  const canManage = hasPermission("roles:manage");

  const [panel, setPanel] = useState<Panel | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<CustomRole | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();
  const rolesQuery = useQuery({
    queryKey: QUERY_ROLES,
    queryFn: listRoles,
    enabled: canView,
  });
  const permissionsQuery = useQuery({
    queryKey: QUERY_PERMISSIONS,
    queryFn: listPermissions,
    enabled: canView,
  });
  const deleteMutation = useMutation({
    mutationFn: (id: string) => runWithStepUp(() => deleteCustomRole(id)),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: QUERY_ROLES });
      setDeleteTarget(null);
    },
    onError: (err) => {
      if (!isStepUpCancelledError(err)) setDeleteError(getApiErrorMessage(err));
    },
  });

  const rows = useMemo<RoleRow[]>(
    () => [
      ...(rolesQuery.data?.custom_roles ?? []).map((role) => ({
        ...role,
        custom: role,
      })),
      ...(rolesQuery.data?.builtin_roles ?? [])
        .map(inOwnLanguage)
        .map((role) => ({
          ...role,
          id: role.role,
          name: role.label,
          custom: null,
        })),
    ],
    [rolesQuery.data, inOwnLanguage],
  );
  const columns = useMemo<TableColumn<RoleRow>[]>(
    () => [
      {
        id: "name",
        header: t("form.name"),
        cell: (role) => (
          <>
            <span className="block">{role.name}</span>
            {role.description ? (
              <span className="text-app-ink-subtle block text-[13px] font-normal">
                {role.description}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "type",
        header: t("type"),
        cell: (role) =>
          role.custom
            ? role.custom.base_role
              ? t("customBasedOn", { role: role.custom.base_role })
              : t("custom")
            : t("builtInBadge"),
      },
      {
        id: "permissions",
        header: t("permissions"),
        align: "end",
        cell: (role) => role.permissions.length,
        sortValue: (role) => role.permissions.length,
      },
    ],
    [t],
  );

  const loadError = rolesQuery.error ?? permissionsQuery.error;
  if (!canView || isForbiddenError(loadError)) {
    return (
      <ForbiddenState
        title={t("title")}
        description={
          canView ? t("errors.accessDenied") : t("errors.permissionRequired")
        }
        requestId={canView ? extractRequestIdFromError(loadError) : null}
      />
    );
  }

  const allPermissions = permissionsQuery.data?.items ?? [];
  const close = () => setPanel(null);
  const create = () => setPanel({ kind: "form", role: null });
  return (
    <TabPage
      description={t("description")}
      actions={
        canManage ? (
          <Button variant="primary" onClick={create}>
            {t("createRole")}
          </Button>
        ) : undefined
      }
    >
      <AdminTable
        label={t("title")}
        columns={columns}
        rows={rows}
        rowId={roleId}
        rowLabel={roleName}
        onRowOpen={(role) => setPanel({ kind: "view", role })}
        rowActions={
          canManage
            ? ({ custom }) =>
                custom
                  ? [
                      {
                        label: t("edit"),
                        onSelect: () =>
                          setPanel({ kind: "form", role: custom }),
                      },
                      {
                        label: t("delete"),
                        danger: true,
                        onSelect: () => {
                          setDeleteTarget(custom);
                          setDeleteError(null);
                        },
                      },
                    ]
                  : []
            : undefined
        }
        isLoading={rolesQuery.isLoading || permissionsQuery.isLoading}
        error={loadError}
        onRetry={() => {
          void rolesQuery.refetch();
          void permissionsQuery.refetch();
        }}
        emptyTitle={t("emptyList")}
      />

      {deleteTarget ? (
        <ConfirmDialog
          open
          title={t("deleteDialog.title", { name: deleteTarget.name })}
          description={t("deleteDialog.description")}
          confirmLabel={t("deleteDialog.confirm")}
          typeToConfirm={deleteTarget.name}
          pending={deleteMutation.isPending}
          error={deleteError}
          onConfirm={() => deleteMutation.mutate(deleteTarget.id)}
          onClose={() => setDeleteTarget(null)}
        />
      ) : null}

      {panel?.kind === "form" ? (
        <RoleFormDrawer
          role={panel.role}
          builtinRoles={rolesQuery.data?.builtin_roles ?? []}
          allPermissions={allPermissions}
          onClose={close}
        />
      ) : null}

      {panel?.kind === "view" ? (
        <Drawer
          open
          onClose={close}
          title={panel.role.name}
          description={panel.role.description}
        >
          <PermissionChecklist
            permissions={allPermissions}
            selected={new Set(panel.role.permissions)}
          />
        </Drawer>
      ) : null}
    </TabPage>
  );
}
