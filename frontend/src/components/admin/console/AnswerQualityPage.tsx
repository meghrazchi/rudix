"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";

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
  return (
    <ConsoleTabs
      page="answerQuality"
      tabs={[
        { id: "trust", content: <AdminTrustAnalyticsPage /> },
        { id: "gaps", content: <AdminQueryAnalyticsPage /> },
      ]}
    />
  );
}
