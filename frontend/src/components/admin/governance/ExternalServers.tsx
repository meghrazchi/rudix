"use client";

import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { ExternalServerForm } from "@/components/admin/governance/ExternalServerForm";
import {
  useGovernance,
  useSaveGovernance,
} from "@/components/admin/governance/use-governance";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { NotAppliedNotice, Notice } from "@/components/admin/kit/Notice";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { Section } from "@/components/admin/kit/Section";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import { Switch } from "@/components/ui/Switch";
import type { TableColumn } from "@/components/ui/table/types";
import type {
  ExternalMcpServerPolicy,
  GovernancePolicyResponse,
} from "@/lib/api/admin-governance";
import { getApiErrorMessage } from "@/lib/api/errors";

const idOf = (server: ExternalMcpServerPolicy) => server.server_id;
type Open =
  | { kind: "form"; server: ExternalMcpServerPolicy | null }
  | { kind: "remove"; server: ExternalMcpServerPolicy }
  | { kind: "expose" };

/** Agent tools for outside apps, and outside servers agents may use. */
export function ExternalServers() {
  const query = useGovernance();
  return (
    <SectionState
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
    >
      {query.data ? <Servers data={query.data} /> : null}
    </SectionState>
  );
}

function Servers({ data }: { data: GovernancePolicyResponse }) {
  const t = useTranslations("adminMcp.servers");
  const [open, setOpen] = useState<Open | null>(null);
  const mutation = useSaveGovernance(() => setOpen(null));
  const { external_mcp_servers: servers, mcp_exposure_enabled: exposed } =
    data.policy;
  const connects = data.mcp_status.feature_enable_external_mcp_connectors;
  const error = mutation.isError ? getApiErrorMessage(mutation.error) : null;
  const show = (next: Open | null) => {
    mutation.reset();
    setOpen(next);
  };
  const without = (id: string) =>
    servers.filter((server) => server.server_id !== id);

  const columns = useMemo<TableColumn<ExternalMcpServerPolicy>[]>(
    () => [
      {
        id: "name",
        header: t("fields.id"),
        cell: (server) => (
          <>
            <span dir="ltr" className="block">
              {server.server_id}
            </span>
            <span
              dir="ltr"
              className="text-app-ink-subtle block text-[13px] font-normal break-all"
            >
              {server.base_url}
            </span>
          </>
        ),
      },
      {
        id: "status",
        header: t("status"),
        cell: (server) => t(server.enabled ? "on" : "off"),
      },
      {
        id: "auth",
        header: t("fields.auth"),
        cell: (server) => t(`auth.${server.auth_type}`),
      },
      {
        id: "tools",
        header: t("fields.allow"),
        cell: (server) => (
          <span dir="ltr">{server.allow_tools.join(", ") || t("none")}</span>
        ),
      },
    ],
    [t],
  );
  const rowActions = (server: ExternalMcpServerPolicy): MenuAction[] => [
    { label: t("edit"), onSelect: () => show({ kind: "form", server }) },
    {
      label: t("remove"),
      danger: true,
      onSelect: () => show({ kind: "remove", server }),
    },
  ];

  return (
    <div className="space-y-8">
      <Section title={t("exposeTitle")}>
        <div className="max-w-[880px] space-y-4">
          <NotAppliedNotice />
          <Switch
            label={t("expose")}
            description={t("exposeHint")}
            checked={exposed}
            disabled={mutation.isPending}
            onCheckedChange={(checked) => {
              if (checked) show({ kind: "expose" });
              else mutation.mutate({ mcp_exposure_enabled: false });
            }}
          />
          {error && !open ? <Notice tone="danger">{error}</Notice> : null}
        </div>
      </Section>
      <Section
        title={t("title")}
        description={t("text")}
        actions={
          <Button onClick={() => show({ kind: "form", server: null })}>
            {t("add")}
          </Button>
        }
      >
        <div className="space-y-4">
          <NotAppliedNotice />
          {connects ? null : (
            <Notice tone="info">
              {t("notConnected")}{" "}
              <code dir="ltr" className="text-[13px]">
                FEATURE_ENABLE_EXTERNAL_MCP_CONNECTORS
              </code>
            </Notice>
          )}
          {data.mcp_status.configured_global_external_servers > 0 ? (
            <p className="text-app-ink-muted text-sm">
              {t("global", {
                count: data.mcp_status.configured_global_external_servers,
              })}
            </p>
          ) : null}
          <AdminTable
            label={t("title")}
            columns={columns}
            rows={servers}
            rowId={idOf}
            rowLabel={idOf}
            rowActions={rowActions}
            isLoading={false}
            emptyTitle={t("empty")}
          />
        </div>
      </Section>
      {open?.kind === "form" ? (
        <ExternalServerForm
          server={open.server}
          taken={without(open.server?.server_id ?? "").map(idOf)}
          pending={mutation.isPending}
          error={error}
          onSubmit={(server) =>
            mutation.mutate({
              external_mcp_servers: [...without(server.server_id), server],
            })
          }
          onClose={() => setOpen(null)}
        />
      ) : null}
      {open?.kind === "remove" ? (
        <ConfirmDialog
          open
          title={t("removeTitle", { name: open.server.server_id })}
          description={t("removeText")}
          confirmLabel={t("remove")}
          destructive
          pending={mutation.isPending}
          error={error}
          onConfirm={() =>
            mutation.mutate({
              external_mcp_servers: without(open.server.server_id),
            })
          }
          onClose={() => setOpen(null)}
        />
      ) : null}
      {open?.kind === "expose" ? (
        <ConfirmDialog
          open
          title={t("exposeConfirm")}
          description={t("exposeConfirmText")}
          confirmLabel={t("exposeYes")}
          pending={mutation.isPending}
          error={error}
          onConfirm={() => mutation.mutate({ mcp_exposure_enabled: true })}
          onClose={() => setOpen(null)}
        />
      ) : null}
    </div>
  );
}
