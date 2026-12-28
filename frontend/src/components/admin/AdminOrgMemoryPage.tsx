"use client";

import { useCallback, useDeferredValue, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { Facts, Section } from "@/components/admin/kit/Section";
import { roleKey } from "@/components/admin/team/teamShared";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Drawer } from "@/components/ui/Overlay";
import type { TableColumn } from "@/components/ui/table/types";
import {
  useUrlFilter,
  useUrlPage,
  useUrlState,
} from "@/components/ui/use-url-state";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  adminArchiveWorkflow,
  adminDeleteWorkflow,
  adminListWorkflows,
  type WorkflowResponse,
  type WorkflowStatus,
  type WorkflowType,
} from "@/lib/api/org-memory";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const PAGE_SIZE = 25;
const TYPES = [
  "audit_evidence_pack",
  "policy_comparison",
  "contract_review",
  "onboarding_faq",
  "custom",
] as const satisfies readonly WorkflowType[];
const STATUSES = ["active", "archived"] as const;
const workflowId = (workflow: WorkflowResponse) => workflow.workflow_id;
const useAudience = () => {
  const t = useTranslations("adminOrgMemory");
  const tTeam = useTranslations("adminTeam");
  return useCallback(
    ({ role_scope }: WorkflowResponse) =>
      role_scope?.map((role) => tTeam(roleKey(role))).join(", ") ||
      t("everyone"),
    [t, tTeam],
  );
};
const workflowName = (workflow: WorkflowResponse) => workflow.name;

/** Saved step templates of the organization. */
export function AdminOrgMemoryPage() {
  const { state } = useAuthSession();
  const role =
    state.status === "authenticated" ? state.session?.role : undefined;
  if (!canViewAdminUsage(role)) return <ForbiddenState />;
  return <Workflows />;
}

function Workflows() {
  const t = useTranslations("adminOrgMemory");
  const audienceOf = useAudience();
  const queryClient = useQueryClient();
  const [search, setSearch] = useUrlState("q", "");
  const [status, setStatus] = useUrlFilter<string>("status", STATUSES);
  const [type, setType] = useUrlFilter<string>("type", TYPES);
  const [page, setPage] = useUrlPage();
  const [open, setOpen] = useState<WorkflowResponse | null>(null);
  const [deleting, setDeleting] = useState<WorkflowResponse | null>(null);
  const term = useDeferredValue(search.trim());

  const params = {
    ...(status ? { status: status as WorkflowStatus } : {}),
    ...(type ? { workflow_type: type as WorkflowType } : {}),
    ...(term ? { query: term } : {}),
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const query = useQuery({
    queryKey: queryKeys.admin.orgMemoryWorkflows(params),
    queryFn: () => adminListWorkflows(params),
    staleTime: 15_000,
  });
  const reload = () =>
    void queryClient.invalidateQueries({ queryKey: ["admin", "memory"] });
  const archiveMutation = useMutation({
    mutationFn: adminArchiveWorkflow,
    onSuccess: reload,
  });
  const deleteMutation = useMutation({
    mutationFn: adminDeleteWorkflow,
    onSuccess: () => {
      setDeleting(null);
      reload();
    },
  });

  const columns = useMemo<TableColumn<WorkflowResponse>[]>(
    () => [
      {
        id: "name",
        header: t("fields.name"),
        cell: (workflow) => (
          <>
            <span className="block break-words">{workflow.name}</span>
            {workflow.description ? (
              <span className="text-app-ink-subtle line-clamp-2 text-[13px] font-normal">
                {workflow.description}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "type",
        header: t("fields.type"),
        cell: (workflow) => t(`types.${workflow.workflow_type}`),
      },
      {
        id: "roles",
        header: t("fields.roles"),
        cell: audienceOf,
      },
      {
        id: "uses",
        header: t("fields.uses"),
        cell: (workflow) => workflow.use_count,
        align: "end",
      },
      {
        id: "status",
        header: t("fields.status"),
        cell: (workflow) => t(`statuses.${workflow.status}`),
      },
      {
        id: "steps",
        header: t("fields.steps"),
        cell: (workflow) => workflow.steps.length,
        align: "end",
        defaultHidden: true,
      },
    ],
    [audienceOf, t],
  );

  /** Every new filter starts at the first page. */
  const fromStart =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      set(value);
      setPage(1);
    };
  return (
    <AdminPage page="memory">
      <p className="text-app-ink-muted max-w-2xl text-sm">{t("explain")}</p>
      {archiveMutation.isError ? (
        <Notice tone="danger" onDismiss={() => archiveMutation.reset()}>
          {getApiErrorMessage(archiveMutation.error)}
        </Notice>
      ) : null}
      <AdminTable
        label={t("label")}
        columns={columns}
        rows={query.data?.items ?? []}
        rowId={workflowId}
        rowLabel={workflowName}
        onRowOpen={setOpen}
        rowActions={(workflow) => [
          { label: t("open"), onSelect: () => setOpen(workflow) },
          ...(workflow.status === "active"
            ? [
                {
                  label: t("archive"),
                  onSelect: () => archiveMutation.mutate(workflow.workflow_id),
                },
              ]
            : []),
          {
            label: t("delete"),
            danger: true,
            onSelect: () => {
              deleteMutation.reset();
              setDeleting(workflow);
            },
          },
        ]}
        search={{
          value: search,
          onChange: fromStart(setSearch),
          placeholder: t("search"),
        }}
        filters={[
          {
            id: "type",
            label: t("fields.type"),
            options: TYPES.map((value) => ({
              value,
              label: t(`types.${value}`),
            })),
            value: type,
            onChange: fromStart(setType),
          },
          {
            id: "status",
            label: t("fields.status"),
            options: STATUSES.map((value) => ({
              value,
              label: t(`statuses.${value}`),
            })),
            value: status,
            onChange: fromStart(setStatus),
          },
        ]}
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: query.data?.total ?? 0,
          onPageChange: setPage,
        }}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("empty")}
        emptyDescription={t("emptyHint")}
      />
      {open ? (
        <Drawer
          open
          onClose={() => setOpen(null)}
          title={open.name}
          description={open.description ?? undefined}
        >
          <div className="space-y-6">
            <Facts
              items={[
                {
                  label: t("fields.type"),
                  value: t(`types.${open.workflow_type}`),
                },
                {
                  label: t("fields.roles"),
                  value: audienceOf(open),
                },
              ]}
            />
            <Section title={t("fields.steps")}>
              <ol className="border-app-border border-t text-sm">
                {open.steps.map((step, index) => (
                  <li
                    key={`${index}:${step.label}`}
                    className="border-app-border border-b py-2"
                  >
                    <span className="text-app-ink block">
                      {index + 1}. {step.label}
                    </span>
                    {step.query_template ? (
                      <span className="text-app-ink-muted block break-words">
                        {step.query_template}
                      </span>
                    ) : null}
                  </li>
                ))}
              </ol>
            </Section>
          </div>
        </Drawer>
      ) : null}
      {deleting ? (
        <ConfirmDialog
          open
          title={t("deleteDialog.title", { name: deleting.name })}
          description={t("deleteDialog.description")}
          confirmLabel={t("delete")}
          pending={deleteMutation.isPending}
          error={
            deleteMutation.isError
              ? getApiErrorMessage(deleteMutation.error)
              : null
          }
          onConfirm={() => deleteMutation.mutate(deleting.workflow_id)}
          onClose={() => setDeleting(null)}
        />
      ) : null}
    </AdminPage>
  );
}
