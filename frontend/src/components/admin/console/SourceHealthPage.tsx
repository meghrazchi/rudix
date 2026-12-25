"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";

const AdminSourceHealthPage = dynamic(
  () =>
    import("@/components/admin/AdminSourceHealthPage").then(
      (module) => module.AdminSourceHealthPage,
    ),
  { loading: ConsoleLoading },
);
const AdminFreshnessThresholdPage = dynamic(
  () =>
    import("@/components/admin/AdminFreshnessThresholdPage").then(
      (module) => module.AdminFreshnessThresholdPage,
    ),
  { loading: ConsoleLoading },
);

/** Outdated and failing sources, and the rules behind it. */
export function SourceHealthPage() {
  return (
    <ConsoleTabs
      page="sourceHealth"
      tabs={[
        { id: "health", content: <AdminSourceHealthPage /> },
        { id: "rules", content: <AdminFreshnessThresholdPage /> },
      ]}
    />
  );
}
