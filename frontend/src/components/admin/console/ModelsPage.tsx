"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import {
  ConsoleTabs,
  type ConsoleTab,
} from "@/components/admin/console/ConsoleTabs";
import { useEffectivePermissions } from "@/lib/use-permissions";

const AdminModelProviderPage = dynamic(
  () =>
    import("@/components/admin/AdminModelProviderPage").then(
      (module) => module.AdminModelProviderPage,
    ),
  { loading: ConsoleLoading },
);
const AdminModelKeysPage = dynamic(
  () =>
    import("@/components/admin/AdminModelKeysPage").then(
      (module) => module.AdminModelKeysPage,
    ),
  { loading: ConsoleLoading },
);
const AdminModelProfilesPage = dynamic(
  () =>
    import("@/components/admin/AdminModelProfilesPage").then(
      (module) => module.AdminModelProfilesPage,
    ),
  { loading: ConsoleLoading },
);
const AdminModelDiagnosticsPage = dynamic(
  () =>
    import("@/components/admin/AdminModelDiagnosticsPage").then(
      (module) => module.AdminModelDiagnosticsPage,
    ),
  { loading: ConsoleLoading },
);

/** Models, keys (own permission), profiles and connection tests. */
export function ModelsPage() {
  const { hasPermission } = useEffectivePermissions();
  const keysTab: ConsoleTab[] = hasPermission("model_credentials:view")
    ? [{ id: "keys", content: <AdminModelKeysPage /> }]
    : [];
  return (
    <ConsoleTabs
      page="models"
      tabs={[
        { id: "models", content: <AdminModelProviderPage /> },
        ...keysTab,
        { id: "profiles", content: <AdminModelProfilesPage /> },
        { id: "diagnostics", content: <AdminModelDiagnosticsPage /> },
      ]}
    />
  );
}
