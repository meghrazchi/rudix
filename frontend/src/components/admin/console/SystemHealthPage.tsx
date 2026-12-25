"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";

const AdminObservabilityPage = dynamic(
  () =>
    import("@/components/admin/AdminObservabilityPage").then(
      (module) => module.AdminObservabilityPage,
    ),
  { loading: ConsoleLoading },
);
const AdminMonitoringPage = dynamic(
  () =>
    import("@/components/admin/AdminMonitoringPage").then(
      (module) => module.AdminMonitoringPage,
    ),
  { loading: ConsoleLoading },
);
const AdminSystemHealthPage = dynamic(
  () =>
    import("@/components/admin/AdminSystemHealthPage").then(
      (module) => module.AdminSystemHealthPage,
    ),
  { loading: ConsoleLoading },
);

/** Services, speed, errors and components. */
export function SystemHealthPage() {
  return (
    <ConsoleTabs
      page="health"
      tabs={[
        { id: "overview", content: <AdminObservabilityPage /> },
        { id: "services", content: <AdminMonitoringPage /> },
        { id: "components", content: <AdminSystemHealthPage /> },
      ]}
    />
  );
}
