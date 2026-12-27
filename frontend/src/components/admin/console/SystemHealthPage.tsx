"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";
import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";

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
  const [value, onChange] = usePeriod();
  const period = <PeriodSelect value={value} onChange={onChange} />;
  return (
    <ConsoleTabs
      page="health"
      tabs={[
        {
          id: "overview",
          content: <AdminObservabilityPage />,
          actions: period,
        },
        { id: "services", content: <AdminMonitoringPage />, actions: period },
        { id: "components", content: <AdminSystemHealthPage /> },
      ]}
    />
  );
}
