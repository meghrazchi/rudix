"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";

const AdminRolesPage = dynamic(
  () =>
    import("@/components/admin/AdminRolesPage").then(
      (module) => module.AdminRolesPage,
    ),
  { loading: ConsoleLoading },
);
const AdminPermissionsPage = dynamic(
  () =>
    import("@/components/admin/AdminPermissionsPage").then(
      (module) => module.AdminPermissionsPage,
    ),
  { loading: ConsoleLoading },
);

/** What each role may do, and access rules for single resources. */
export function RolesConsolePage() {
  return (
    <ConsoleTabs
      page="roles"
      tabs={[
        { id: "roles", content: <AdminRolesPage /> },
        { id: "access", content: <AdminPermissionsPage /> },
      ]}
    />
  );
}
