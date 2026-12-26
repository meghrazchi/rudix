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
const AccessSection = dynamic(
  () =>
    import("@/components/admin/permissions/AccessSection").then(
      (module) => module.AccessSection,
    ),
  { loading: ConsoleLoading },
);

/** What each role may do, exceptions for single resources, and conflicts. */
export function RolesConsolePage() {
  return (
    <ConsoleTabs
      page="roles"
      tabs={[
        { id: "roles", content: <AdminRolesPage /> },
        { id: "matrix", content: <AccessSection kind="matrix" /> },
        { id: "access", content: <AccessSection kind="grant" /> },
        { id: "denies", content: <AccessSection kind="deny" /> },
        { id: "conflicts", content: <AccessSection kind="conflicts" /> },
      ]}
    />
  );
}
