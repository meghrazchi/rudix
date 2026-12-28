"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";

const AdminAgentPolicyPage = dynamic(
  () =>
    import("@/components/admin/AdminAgentPolicyPage").then(
      (module) => module.AdminAgentPolicyPage,
    ),
  { loading: ConsoleLoading },
);
const AdminChatToolsPage = dynamic(
  () =>
    import("@/components/admin/AdminChatToolsPage").then(
      (module) => module.AdminChatToolsPage,
    ),
  { loading: ConsoleLoading },
);
const AdminGovernancePage = dynamic(
  () =>
    import("@/components/admin/AdminGovernancePage").then(
      (module) => module.AdminGovernancePage,
    ),
  { loading: ConsoleLoading },
);
const AdminMCPPage = dynamic(
  () =>
    import("@/components/admin/AdminMCPPage").then(
      (module) => module.AdminMCPPage,
    ),
  { loading: ConsoleLoading },
);

/** Budgets, tools, approvals and external agents. */
export function AgentSettingsPage() {
  return (
    <ConsoleTabs
      page="agentSettings"
      tabs={[
        { id: "budgets", content: <AdminAgentPolicyPage /> },
        { id: "tools", content: <AdminChatToolsPage /> },
        { id: "approvals", content: <AdminGovernancePage /> },
        { id: "external", content: <AdminMCPPage /> },
      ]}
    />
  );
}
