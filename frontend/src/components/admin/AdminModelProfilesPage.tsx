"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Disclosure, Facts } from "@/components/admin/kit/Section";
import { TaskModelForm } from "@/components/admin/models/TaskModelForm";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  deleteModelProfile,
  getEffectiveModelPolicy,
  listModelProfiles,
  type ModelProfileResponse,
  type ResolvedTaskProfile,
  type TaskType,
} from "@/lib/api/model-profiles";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const TASKS: readonly TaskType[] = [
  "chat",
  "summarization",
  "comparison",
  "embeddings",
  "evaluations",
  "evaluation_judge",
  "agentic",
  "utility",
  "rerank",
];
const SERVER_FLAGS = [
  ["localModels", "feature_local_llm_enabled"],
  ["localEmbeddings", "feature_local_embeddings_enabled"],
  ["fallback", "feature_fallback_enabled"],
  ["requestOverride", "feature_request_override_enabled"],
] as const;

type Row = {
  task: TaskType;
  resolved: ResolvedTaskProfile | undefined;
  existing: ModelProfileResponse | undefined;
};
const rowTask = (row: Row) => row.task;

/** Another model for one kind of work. */
export function AdminModelProfilesPage() {
  const { state } = useAuthSession();
  if (!canViewAdminUsage(state.session?.role)) return <ForbiddenState />;
  return <TaskModels />;
}

function TaskModels() {
  const t = useTranslations("adminModelProfiles");
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<Row | null>(null);
  const [resetting, setResetting] = useState<TaskType | null>(null);

  const listQuery = useQuery({
    queryKey: queryKeys.modelProfiles.list,
    queryFn: listModelProfiles,
  });
  const effectiveQuery = useQuery({
    queryKey: queryKeys.modelProfiles.effective,
    queryFn: getEffectiveModelPolicy,
  });
  const reload = () =>
    void queryClient.invalidateQueries({
      queryKey: queryKeys.modelProfiles.all,
    });
  const resetMutation = useMutation({
    mutationFn: (task: TaskType) => deleteModelProfile(task),
    onSuccess: () => {
      setResetting(null);
      reload();
    },
  });

  const columns = useMemo<TableColumn<Row>[]>(
    () => [
      {
        id: "task",
        header: t("columns.task"),
        cell: ({ task }) => t(`tasks.${task}`),
      },
      {
        id: "model",
        header: t("columns.model"),
        cell: ({ resolved }) =>
          resolved ? (
            <>
              <bdi dir="ltr" className="block break-words">
                {resolved.base_model}
              </bdi>
              <span className="text-app-ink-subtle text-[13px]">
                {resolved.provider_type}
              </span>
            </>
          ) : (
            "-"
          ),
      },
      {
        id: "source",
        header: t("columns.source"),
        cell: ({ existing }) =>
          t(existing ? "sources.org_profile" : "sources.env_default"),
      },
    ],
    [t],
  );

  const policy = effectiveQuery.data;
  const isLoading = effectiveQuery.isLoading || listQuery.isLoading;
  // Without the own choices a save could overwrite one nobody has seen.
  const error = effectiveQuery.error ?? listQuery.error;
  const rows = TASKS.map((task) => ({
    task,
    resolved: policy?.profiles.find((item) => item.task_type === task),
    existing: listQuery.data?.items.find((item) => item.task_type === task),
  }));
  return (
    <TabPage description={t("explain")}>
      <AdminTable
        label={t("label")}
        columns={columns}
        rows={rows}
        rowId={rowTask}
        rowLabel={(row) => t(`tasks.${row.task}`)}
        onRowOpen={setEditing}
        rowActions={(row) => [
          { label: t("edit"), onSelect: () => setEditing(row) },
          ...(row.existing
            ? [
                {
                  label: t("reset"),
                  onSelect: () => {
                    resetMutation.reset();
                    setResetting(row.task);
                  },
                },
              ]
            : []),
        ]}
        isLoading={isLoading}
        error={error}
        onRetry={() => {
          void effectiveQuery.refetch();
          void listQuery.refetch();
        }}
      />
      {policy && !error ? (
        <Disclosure label={t("server.title")}>
          <p className="text-app-ink-muted mb-4 text-sm">{t("server.hint")}</p>
          <Facts
            items={SERVER_FLAGS.map(([label, flag]) => ({
              label: t(`server.${label}`),
              value: t(policy[flag] ? "server.on" : "server.off"),
            }))}
          />
        </Disclosure>
      ) : null}
      {editing ? (
        <TaskModelForm
          {...editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            reload();
          }}
        />
      ) : null}
      {resetting ? (
        <ConfirmDialog
          open
          title={t("resetTitle", { task: t(`tasks.${resetting}`) })}
          description={
            resetting === "embeddings"
              ? `${t("resetDescription")} ${t("resetEmbeddings")}`
              : t("resetDescription")
          }
          confirmLabel={t("reset")}
          destructive={false}
          pending={resetMutation.isPending}
          error={
            resetMutation.isError
              ? getApiErrorMessage(resetMutation.error)
              : null
          }
          onConfirm={() => resetMutation.mutate(resetting)}
          onClose={() => setResetting(null)}
        />
      ) : null}
    </TabPage>
  );
}
