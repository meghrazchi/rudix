"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";
import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";

const AdminTrustAnalyticsPage = dynamic(
  () =>
    import("@/components/admin/AdminTrustAnalyticsPage").then(
      (module) => module.AdminTrustAnalyticsPage,
    ),
  { loading: ConsoleLoading },
);
const AdminQueryAnalyticsPage = dynamic(
  () =>
    import("@/components/admin/AdminQueryAnalyticsPage").then(
      (module) => module.AdminQueryAnalyticsPage,
    ),
  { loading: ConsoleLoading },
);

/** Trust in answers and questions without an answer. */
export function AnswerQualityPage() {
  const [value, onChange] = usePeriod();
  const period = <PeriodSelect value={value} onChange={onChange} />;
  return (
    <ConsoleTabs
      page="answerQuality"
      tabs={[
        { id: "trust", content: <AdminTrustAnalyticsPage />, actions: period },
        { id: "gaps", content: <AdminQueryAnalyticsPage />, actions: period },
      ]}
    />
  );
}
