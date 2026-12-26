"use client";

import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { ConflictsTab } from "@/components/admin/permissions/ConflictsTab";
import { ResourceAccessTab } from "@/components/admin/permissions/ResourceAccessTab";
import { RoleMatrixTab } from "@/components/admin/permissions/RoleMatrixTab";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { usePermissions } from "@/lib/use-permissions";

export type AccessSectionKind = "matrix" | "grant" | "deny" | "conflicts";

/** One tab of "Roles and access"; each needs `roles:view`. */
export function AccessSection({ kind }: { kind: AccessSectionKind }) {
  const t = useTranslations("adminPermissions");
  const { hasPermission } = usePermissions();
  if (!hasPermission("roles:view")) {
    return (
      <ForbiddenState
        title={t("title")}
        description={t("errors.pagePermissionRequired")}
      />
    );
  }
  const canManage = hasPermission("roles:manage");
  return (
    <TabPage>
      {kind === "matrix" ? (
        <RoleMatrixTab canManage={canManage} />
      ) : kind === "conflicts" ? (
        <ConflictsTab canManage={canManage} />
      ) : (
        <ResourceAccessTab key={kind} kind={kind} canManage={canManage} />
      )}
    </TabPage>
  );
}
