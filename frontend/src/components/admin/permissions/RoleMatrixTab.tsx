"use client";

import { Fragment, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  PermissionMark,
  formatCategory,
  groupByCategory,
} from "@/components/admin/permissions/permissionsShared";
import {
  PermissionChecklist,
  togglePermission,
} from "@/components/admin/roles/PermissionChecklist";
import { useBuiltInRoleTexts } from "@/components/admin/roles/use-built-in-role-texts";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  getRoleMatrix,
  updateRolePermissions,
  type RoleMatrixEntry,
} from "@/lib/api/permissions";
import { queryKeys } from "@/lib/api/query";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";

/** All built-in roles side by side; a role is edited in a drawer. */
export function RoleMatrixTab({ canManage }: { canManage: boolean }) {
  const t = useTranslations("adminPermissions");
  const inOwnLanguage = useBuiltInRoleTexts();
  const [editing, setEditing] = useState<RoleMatrixEntry | null>(null);
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: queryKeys.adminPermissions.roleMatrix,
    queryFn: getRoleMatrix,
  });

  if (isForbiddenError(error)) {
    return (
      <ForbiddenState
        title={t("tabs.roleMatrix")}
        description={t("errors.rolesViewRequired")}
        requestId={extractRequestIdFromError(error)}
        backHref="/admin"
      />
    );
  }
  const roles = (data?.roles ?? []).map(inOwnLanguage);
  const allPermissions = data?.all_permissions ?? [];
  const groups = Object.entries(groupByCategory(allPermissions));
  const headCell = "bg-app-surface sticky top-0 z-10 px-2 py-2.5 align-bottom";
  return (
    <SectionState
      isLoading={isLoading}
      error={error}
      onRetry={() => void refetch()}
      isEmpty={roles.length === 0}
      emptyTitle={t("matrix.empty")}
    >
      <p className="text-app-ink-muted max-w-2xl text-sm">
        {t("matrix.legend")}
      </p>
      <div className="mt-4 overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-app-border border-b">
              <th className={`${headCell} text-app-ink-muted text-start`}>
                {t("permission")}
              </th>
              {roles.map((role) => (
                <th
                  key={role.role}
                  className={`${headCell} text-app-ink text-center font-medium`}
                >
                  <span className="block">{role.label}</span>
                  {canManage ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={t("matrix.editRole", { role: role.label })}
                      onClick={() => setEditing(role)}
                    >
                      {t("edit")}
                    </Button>
                  ) : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {groups.map(([category, permissions]) => (
              <Fragment key={category}>
                <tr>
                  <th
                    scope="rowgroup"
                    colSpan={roles.length + 1}
                    className="text-app-ink px-2 pt-6 pb-2 text-start font-semibold"
                  >
                    {formatCategory(category)}
                  </th>
                </tr>
                {permissions.map((permission) => (
                  <tr key={permission} className="border-app-border border-b">
                    <th
                      scope="row"
                      className="text-app-ink-muted px-2 py-2 text-start font-normal break-words"
                    >
                      {permission}
                    </th>
                    {roles.map((role) => (
                      <td key={role.role} className="px-2 py-2 text-center">
                        <PermissionMark
                          has={role.permissions.includes(permission)}
                          overridden={role.overridden_permissions.includes(
                            permission,
                          )}
                        />
                      </td>
                    ))}
                  </tr>
                ))}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      {editing ? (
        <EditRoleDrawer
          role={editing}
          allPermissions={allPermissions}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </SectionState>
  );
}

function EditRoleDrawer({
  role,
  allPermissions,
  onClose,
}: {
  role: RoleMatrixEntry;
  allPermissions: readonly string[];
  onClose: () => void;
}) {
  const t = useTranslations("adminPermissions");
  const queryClient = useQueryClient();
  // 0.9.0 (R09-02): role-matrix writes may need a step-up.
  const { runWithStepUp } = useStepUp();
  const [selected, setSelected] = useState<ReadonlySet<string>>(
    new Set(role.permissions),
  );
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const saveMutation = useMutation({
    mutationFn: () =>
      runWithStepUp(() =>
        updateRolePermissions(role.role, Array.from(selected)),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.adminPermissions.roleMatrix,
      });
      onClose();
    },
    onError: (err) => {
      setConfirming(false);
      if (!isStepUpCancelledError(err)) setError(getApiErrorMessage(err));
    },
  });

  function save() {
    setError(null);
    // Every owner is affected, so the owner role is asked for once more.
    if (role.role === "owner") setConfirming(true);
    else saveMutation.mutate();
  }

  if (confirming) {
    return (
      <ConfirmDialog
        open
        title={t("matrix.confirmOwnerTitle")}
        description={t("matrix.confirmOwnerDescription")}
        confirmLabel={t("confirmChange")}
        pending={saveMutation.isPending}
        onConfirm={() => saveMutation.mutate()}
        onClose={() => setConfirming(false)}
      />
    );
  }
  return (
    <Drawer
      open
      onClose={onClose}
      title={t("matrix.editRole", { role: role.label })}
      description={role.description}
      footer={
        <>
          <Button onClick={onClose} disabled={saveMutation.isPending}>
            {t("cancel")}
          </Button>
          <Button
            variant="primary"
            onClick={save}
            loading={saveMutation.isPending}
          >
            {t("saveChanges")}
          </Button>
        </>
      }
    >
      {error ? (
        <p role="alert" className="text-app-danger mb-4">
          {error}
        </p>
      ) : null}
      <PermissionChecklist
        permissions={allPermissions.map((permission) => ({
          permission,
          category: permission.split(":")[0],
          description: "",
        }))}
        selected={selected}
        onToggle={(permission) =>
          setSelected((current) => togglePermission(current, permission))
        }
      />
    </Drawer>
  );
}
