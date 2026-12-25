"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { When } from "@/components/admin/kit/When";
import { Dialog } from "@/components/ui/Overlay";
import type { TableColumn } from "@/components/ui/table/types";
import {
  listMCPAuditEvents,
  listMCPTools,
  type MCPAuditEvent,
  type MCPToolInfo,
} from "@/lib/api/mcp";
import { queryKeys } from "@/lib/api/query";

const toolName = (tool: MCPToolInfo) => tool.public_name;
const eventId = (event: MCPAuditEvent) => event.id;
const EVENTS = 50;

/** Tools an outside app sees. */
export function McpTools() {
  const t = useTranslations("adminMcp.tools");
  const query = useQuery({
    queryKey: queryKeys.admin.mcpTools,
    queryFn: listMCPTools,
  });
  const columns = useMemo<TableColumn<MCPToolInfo>[]>(
    () => [
      {
        id: "name",
        header: t("name"),
        cell: (tool) => (
          <>
            <span dir="ltr" className="block break-words">
              {tool.public_name}
            </span>
            <span className="text-app-ink-subtle block text-[13px] font-normal">
              {tool.deprecated_alias ? t("oldName") : tool.description}
            </span>
          </>
        ),
      },
      {
        id: "capability",
        header: t("needs"),
        cell: (tool) => <span dir="ltr">{tool.capability}</span>,
      },
    ],
    [t],
  );
  const tools = query.data?.items ?? [];
  return (
    <AdminTable
      label={t("title")}
      columns={columns}
      rows={[
        ...tools.filter((tool) => !tool.deprecated_alias),
        ...tools.filter((tool) => tool.deprecated_alias),
      ]}
      rowId={toolName}
      rowLabel={toolName}
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
      emptyTitle={t("empty")}
      emptyDescription={t("emptyHint")}
    />
  );
}

/** The latest changes and calls of outside apps. */
export function McpActivity() {
  const t = useTranslations("adminMcp.activity");
  const [open, setOpen] = useState<MCPAuditEvent | null>(null);
  const query = useQuery({
    queryKey: queryKeys.admin.mcpAuditEvents(),
    queryFn: () => listMCPAuditEvents({ limit: EVENTS }),
  });
  const columns = useMemo<TableColumn<MCPAuditEvent>[]>(
    () => [
      {
        id: "action",
        header: t("action"),
        cell: (event) => <span dir="ltr">{event.action}</span>,
      },
      {
        id: "what",
        header: t("what"),
        cell: (event) => event.resource_type ?? "",
      },
      {
        id: "when",
        header: t("when"),
        cell: (event) => <When value={event.created_at} />,
      },
      {
        id: "person",
        header: t("person"),
        defaultHidden: true,
        cell: (event) => <span dir="ltr">{event.user_id}</span>,
      },
    ],
    [t],
  );
  return (
    <>
      <AdminTable
        label={t("title")}
        columns={columns}
        rows={query.data?.items ?? []}
        rowId={eventId}
        rowLabel={eventId}
        onRowOpen={setOpen}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("empty")}
      />
      {open ? (
        <Dialog open title={open.action} onClose={() => setOpen(null)}>
          <pre
            dir="ltr"
            className="text-app-ink overflow-x-auto text-[13px] whitespace-pre-wrap"
          >
            {JSON.stringify(open.metadata, null, 2)}
          </pre>
        </Dialog>
      ) : null}
    </>
  );
}
