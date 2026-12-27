"use client";

import { useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ToolRuleForm } from "@/components/admin/agent-policy/ToolRuleForm";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { StateText } from "@/components/admin/kit/StateText";
import { roleKey } from "@/components/admin/team/teamShared";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlState } from "@/components/ui/use-url-state";
import {
  deleteToolPolicy,
  type AgentPolicyResponse,
  type ToolPolicyOverrideState,
} from "@/lib/api/admin-agent-policy";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

const nameOf = (tool: ToolPolicyOverrideState) => tool.tool_name;

/** Every tool of agents with the rule that applies to it. */
export function AgentTools({
  policy,
  isLoading,
  error,
  onRetry,
}: {
  policy: AgentPolicyResponse | undefined;
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  const t = useTranslations("adminAgents");
  const tTeam = useTranslations("adminTeam");
  const queryClient = useQueryClient();
  const [search, setSearch] = useUrlState("q", "");
  const [open, setOpen] = useState<{
    kind: "edit" | "reset";
    tool: ToolPolicyOverrideState;
  } | null>(null);
  const done = () => {
    setOpen(null);
    void queryClient.invalidateQueries({
      queryKey: queryKeys.admin.agentPolicy,
    });
    void queryClient.invalidateQueries({
      queryKey: queryKeys.admin.chatToolsAvailability,
    });
  };
  const resetMutation = useMutation({
    mutationFn: deleteToolPolicy,
    onSuccess: done,
  });

  const columns = useMemo<TableColumn<ToolPolicyOverrideState>[]>(
    () => [
      {
        id: "name",
        header: t("tool"),
        cell: (tool) => (
          <span dir="ltr" className="break-words">
            {tool.tool_name}
          </span>
        ),
      },
      {
        id: "status",
        header: t("status"),
        cell: (tool) =>
          tool.within_spec_budget === false ? (
            <StateText tone="warning" label={t("tooLong")} />
          ) : (
            t(tool.enabled ? "on" : "off")
          ),
      },
      {
        id: "approval",
        header: t("asksFirst"),
        cell: (tool) => t(tool.approval_required ? "yes" : "no"),
      },
      {
        id: "roles",
        header: t("roles"),
        cell: (tool) =>
          tool.required_roles.map((role) => tTeam(roleKey(role))).join(", "),
      },
      {
        id: "calls",
        header: t("calls"),
        align: "end",
        cell: (tool) => tool.max_calls_per_run,
      },
      {
        id: "own",
        header: t("rules"),
        cell: (tool) => t(tool.is_overridden ? "own" : "default"),
      },
      {
        id: "size",
        header: t("size"),
        align: "end",
        defaultHidden: true,
        cell: (tool) => tool.spec_tokens ?? t("notOffered"),
      },
    ],
    [t, tTeam],
  );

  function rowActions(tool: ToolPolicyOverrideState): MenuAction[] {
    const show = (kind: "edit" | "reset") => () => {
      resetMutation.reset();
      setOpen({ kind, tool });
    };
    return [
      { label: t("edit"), onSelect: show("edit") },
      ...(tool.is_overridden
        ? [{ label: t("useDefault"), onSelect: show("reset") }]
        : []),
    ];
  }

  const tools = (policy?.resolved_tools ?? []).filter((tool) =>
    tool.tool_name.toLowerCase().includes(search.trim().toLowerCase()),
  );
  return (
    <>
      <AdminTable
        label={t("toolsTitle")}
        columns={columns}
        rows={tools}
        rowId={nameOf}
        rowLabel={nameOf}
        rowActions={rowActions}
        search={{
          value: search,
          onChange: setSearch,
          placeholder: t("searchTools"),
        }}
        isLoading={isLoading}
        error={error}
        onRetry={onRetry}
        emptyTitle={t("noTools")}
      />
      {open?.kind === "edit" ? (
        <ToolRuleForm
          tool={open.tool}
          own={policy?.tool_overrides.find(
            (own) => own.tool_name === open.tool.tool_name,
          )}
          onSaved={done}
          onClose={() => setOpen(null)}
        />
      ) : null}
      {open?.kind === "reset" ? (
        <ConfirmDialog
          open
          title={t("resetTitle", { name: open.tool.tool_name })}
          description={t("resetText")}
          confirmLabel={t("useDefault")}
          pending={resetMutation.isPending}
          error={
            resetMutation.isError
              ? getApiErrorMessage(resetMutation.error)
              : null
          }
          onConfirm={() => resetMutation.mutate(open.tool.tool_name)}
          onClose={() => setOpen(null)}
        />
      ) : null}
    </>
  );
}
