"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { wordFor } from "@/components/admin/kit/words";
import { roleKey } from "@/components/admin/team/teamShared";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import type { TableColumn } from "@/components/ui/table/types";
import {
  getChatToolsAvailability,
  type ChatToolAvailabilityEntry,
} from "@/lib/api/admin-chat-tools";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const NAMES = [
  "document_search",
  "collection_search",
  "connector_search",
  "graph_search",
  "citation_preview",
  "evaluation_lookup",
  "feedback_creation",
  "document_lifecycle_lookup",
];
const nameOf = (tool: ChatToolAvailabilityEntry) => tool.name;

/** Tools the chat may use while it writes an answer. */
export function AdminChatToolsPage() {
  const { state } = useAuthSession();
  return canViewAdminUsage(state.session?.role) ? (
    <ChatTools />
  ) : (
    <ForbiddenState />
  );
}

function ChatTools() {
  const t = useTranslations("adminAgents");
  const tTeam = useTranslations("adminTeam");
  const query = useQuery({
    queryKey: queryKeys.admin.chatToolsAvailability,
    queryFn: getChatToolsAvailability,
    staleTime: 30_000,
  });
  const columns = useMemo<TableColumn<ChatToolAvailabilityEntry>[]>(() => {
    const reason = (tool: ChatToolAvailabilityEntry) => {
      if (!tool.feature_available) return "offOnServer";
      if (!tool.org_policy_enabled) return "offByRule";
      return tool.approval_required ? "needsApproval" : "notAvailable";
    };
    return [
      {
        id: "name",
        header: t("tool"),
        cell: (tool) => (
          <>
            <span className="block">
              {wordFor(NAMES, tool.name, (name) => t(`chat.${name}.name`))}
            </span>
            <span className="text-app-ink-subtle block text-[13px] font-normal">
              {NAMES.includes(tool.name)
                ? t(`chat.${tool.name}.text`)
                : tool.purpose}
            </span>
          </>
        ),
      },
      {
        id: "status",
        header: t("status"),
        cell: (tool) =>
          tool.available ? (
            t("available")
          ) : (
            <StateText tone="warning" label={t(reason(tool))} />
          ),
      },
      {
        id: "roles",
        header: t("roles"),
        cell: (tool) =>
          tool.required_roles.map((role) => tTeam(roleKey(role))).join(", "),
      },
      {
        id: "permission",
        header: t("permission"),
        defaultHidden: true,
        cell: (tool) => <code dir="ltr">{tool.required_permission}</code>,
      },
      {
        id: "flag",
        header: t("flag"),
        defaultHidden: true,
        cell: (tool) =>
          tool.feature_flag ? (
            <code dir="ltr">{tool.feature_flag}</code>
          ) : (
            t("none")
          ),
      },
    ];
  }, [t, tTeam]);

  return (
    <TabPage description={t("chatText")}>
      {query.data?.feature_enabled === false ? (
        <Notice tone="warning">
          {t("chatOff")}{" "}
          <code dir="ltr" className="text-[13px]">
            FEATURE_ENABLE_CHAT_TOOL_ORCHESTRATION
          </code>
        </Notice>
      ) : null}
      <AdminTable
        label={t("chatLabel")}
        columns={columns}
        rows={query.data?.tools ?? []}
        rowId={nameOf}
        rowLabel={nameOf}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("noTools")}
      />
    </TabPage>
  );
}
