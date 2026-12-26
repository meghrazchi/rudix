"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";

const AdminAccessDebuggerPage = dynamic(
  () =>
    import("@/components/admin/AdminAccessDebuggerPage").then(
      (module) => module.AdminAccessDebuggerPage,
    ),
  { loading: ConsoleLoading },
);
const AdminPermissionsAccessPage = dynamic(
  () =>
    import("@/components/admin/AdminPermissionsAccessPage").then(
      (module) => module.AdminPermissionsAccessPage,
    ),
  { loading: ConsoleLoading },
);

/** Why a person can or cannot see something. */
export function AccessCheckerPage() {
  return (
    <ConsoleTabs
      page="accessChecker"
      tabs={[
        { id: "check", content: <AdminAccessDebuggerPage /> },
        { id: "report", content: <AdminPermissionsAccessPage /> },
      ]}
    />
  );
}
