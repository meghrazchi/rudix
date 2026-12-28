"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ExternalServers } from "@/components/admin/governance/ExternalServers";
import { TabPage } from "@/components/admin/kit/AdminPage";
import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { McpAccessForm } from "@/components/admin/mcp/McpAccessForm";
import { McpConnect } from "@/components/admin/mcp/McpConnect";
import { McpActivity, McpTools } from "@/components/admin/mcp/McpLists";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { SectionState } from "@/components/ui/SectionState";
import { getMCPPolicy, getMCPStatus } from "@/lib/api/mcp";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";
import { usePermissions } from "@/lib/use-permissions";

/** Outside AI apps that use this workspace, and outside servers for agents. */
export function AdminMCPPage() {
  const t = useTranslations("adminMcp");
  const { hasPermission } = usePermissions();
  const { state } = useAuthSession();
  const canManage = hasPermission("mcp:manage");
  const isAdmin = canViewAdminUsage(state.session?.role);
  if (!canManage && !isAdmin) return <ForbiddenState />;
  return (
    <TabPage description={t("explain")}>
      {canManage ? <OutsideApps /> : null}
      {isAdmin ? <ExternalServers /> : null}
      {canManage ? (
        <Section title={t("activity.title")}>
          <McpActivity />
        </Section>
      ) : null}
    </TabPage>
  );
}

function OutsideApps() {
  const t = useTranslations("adminMcp");
  const policyQuery = useQuery({
    queryKey: queryKeys.admin.mcpPolicy,
    queryFn: getMCPPolicy,
  });
  const statusQuery = useQuery({
    queryKey: queryKeys.admin.mcpStatus,
    queryFn: getMCPStatus,
  });
  const status = statusQuery.data;
  return (
    <>
      {status && !status.feature_enabled ? (
        <Notice tone="warning">
          {t("off")}{" "}
          <code dir="ltr" className="text-[13px]">
            FEATURE_ENABLE_MCP
          </code>
        </Notice>
      ) : null}
      {status && !status.auth_required ? (
        <Notice tone="danger">{t("noSignIn")}</Notice>
      ) : null}
      <SectionState
        isLoading={policyQuery.isLoading}
        error={policyQuery.error}
        onRetry={() => void policyQuery.refetch()}
      >
        {policyQuery.data ? <McpAccessForm policy={policyQuery.data} /> : null}
      </SectionState>
      <Section title={t("connect.title")}>
        <SectionState
          isLoading={statusQuery.isLoading}
          error={statusQuery.error}
          onRetry={() => void statusQuery.refetch()}
        >
          {status ? <McpConnect status={status} /> : null}
        </SectionState>
      </Section>
      <Section title={t("tools.title")}>
        <McpTools />
      </Section>
    </>
  );
}
