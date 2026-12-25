"use client";

import { Input, Select } from "@/components/ui/Input";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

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
import { isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";

const WORKFLOW_TYPE_LABELS: Record<WorkflowType, string> = {
  audit_evidence_pack: "Audit Evidence Pack",
  policy_comparison: "Policy Comparison",
  contract_review: "Contract Review",
  onboarding_faq: "Onboarding FAQ",
  custom: "Custom",
};

const STATUS_FILTER_OPTIONS: {
  value: WorkflowStatus | "all";
  label: string;
}[] = [
  { value: "all", label: "All" },
  { value: "active", label: "Active" },
  { value: "archived", label: "Archived" },
];

function WorkflowTypeBadge({ type }: { type: WorkflowType }) {
  const colours: Record<WorkflowType, string> = {
    audit_evidence_pack: "bg-app-accent-soft text-app-accent border-app-border",
    policy_comparison: "bg-app-accent-soft text-app-accent border-app-border",
    contract_review: "bg-app-warning-soft text-app-warning border-app-warning",
    onboarding_faq: "bg-app-success-soft text-app-success border-app-success",
    custom: "bg-app-subtle text-app-ink-muted border-app-border",
  };
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${colours[type]}`}
    >
      {WORKFLOW_TYPE_LABELS[type]}
    </span>
  );
}

function StatusBadge({ status }: { status: WorkflowStatus }) {
  if (status === "active") {
    return (
      <span className="text-app-ink-muted inline-flex items-center text-[13px] font-semibold">
        Active
      </span>
    );
  }
  return (
    <span className="text-app-ink-subtle inline-flex items-center text-[13px] font-semibold">
      Archived
    </span>
  );
}

function WorkflowRow({
  workflow,
  onArchive,
  onDelete,
  isArchiving,
  isDeleting,
}: {
  workflow: WorkflowResponse;
  onArchive: (id: string) => void;
  onDelete: (id: string) => void;
  isArchiving: boolean;
  isDeleting: boolean;
}) {
  const [confirmDelete, setConfirmDelete] = useState(false);

  return (
    <tr className="hover:bg-app-subtle">
      <td className="px-4 py-3 align-top">
        <div className="text-app-ink text-sm font-medium">{workflow.name}</div>
        {workflow.description ? (
          <div className="text-app-ink-subtle mt-0.5 line-clamp-2 text-[13px]">
            {workflow.description}
          </div>
        ) : null}
      </td>
      <td className="px-4 py-3 align-top">
        <WorkflowTypeBadge type={workflow.workflow_type} />
      </td>
      <td className="px-4 py-3 align-top">
        <StatusBadge status={workflow.status} />
      </td>
      <td className="text-app-ink px-4 py-3 align-top text-sm">
        {workflow.steps.length}
      </td>
      <td className="text-app-ink px-4 py-3 align-top text-sm">
        {workflow.use_count}
      </td>
      <td className="px-4 py-3 align-top">
        {workflow.role_scope ? (
          <div className="flex flex-wrap gap-1">
            {workflow.role_scope.map((r) => (
              <span
                key={r}
                className="bg-app-muted text-app-ink-muted inline-flex rounded px-1.5 py-0.5 text-[13px]"
              >
                {r}
              </span>
            ))}
          </div>
        ) : (
          <span className="text-app-ink-subtle text-[13px] italic">
            All roles
          </span>
        )}
      </td>
      <td className="px-4 py-3 align-top">
        <div className="flex items-center gap-2">
          {workflow.status === "active" ? (
            <button
              onClick={() => onArchive(workflow.workflow_id)}
              disabled={isArchiving}
              className="app-focus text-app-warning hover:text-app-warning rounded text-[13px] disabled:opacity-50"
            >
              Archive
            </button>
          ) : null}
          {confirmDelete ? (
            <span className="flex items-center gap-1">
              <button
                onClick={() => onDelete(workflow.workflow_id)}
                disabled={isDeleting}
                className="app-focus text-app-danger hover:text-app-danger rounded text-[13px] font-semibold disabled:opacity-50"
              >
                Confirm delete
              </button>
              <button
                onClick={() => setConfirmDelete(false)}
                className="app-focus text-app-ink-subtle hover:text-app-ink rounded text-[13px]"
              >
                Cancel
              </button>
            </span>
          ) : (
            <button
              onClick={() => setConfirmDelete(true)}
              className="app-focus text-app-danger hover:text-app-danger rounded text-[13px]"
            >
              Delete
            </button>
          )}
        </div>
      </td>
    </tr>
  );
}

export function AdminOrgMemoryPage() {
  const { state } = useAuthSession();
  const session = state.status === "authenticated" ? state.session : null;
  const role = session?.role ?? null;
  const canView = canViewAdminUsage(role);

  const [statusFilter, setStatusFilter] = useState<WorkflowStatus | "all">(
    "all",
  );
  const [typeFilter, setTypeFilter] = useState<WorkflowType | "">("");
  const [searchQuery, setSearchQuery] = useState("");

  const queryClient = useQueryClient();

  const params = {
    ...(statusFilter !== "all" ? { status: statusFilter } : {}),
    ...(typeFilter ? { workflow_type: typeFilter } : {}),
    ...(searchQuery.trim() ? { query: searchQuery.trim() } : {}),
  };

  const { data, isLoading, error } = useQuery({
    queryKey: queryKeys.admin.orgMemoryWorkflows(params),
    queryFn: () => adminListWorkflows(params),
    enabled: canView,
    staleTime: 15_000,
  });

  const archiveMutation = useMutation({
    mutationFn: adminArchiveWorkflow,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin", "memory"] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: adminDeleteWorkflow,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin", "memory"] });
    },
  });

  if (!canView) return <ForbiddenState />;
  if (error) {
    if (isForbiddenError(error)) return <ForbiddenState />;
    return (
      <ErrorState
        title="Failed to load org memory workflows"
        description="Try again after reloading the page."
      />
    );
  }

  const items = data?.items ?? [];

  return (
    <div className="space-y-6 p-6">
      <div>
        <h1 className="text-app-ink text-xl font-semibold">Org Memory</h1>
        <p className="text-app-ink-subtle mt-1 text-sm">
          Review and manage saved organisation workflows and procedural memory.
          Workflows store reusable step templates — no raw document text is
          persisted.
        </p>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="border-app-border flex overflow-hidden rounded border text-[13px]">
          {STATUS_FILTER_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              onClick={() => setStatusFilter(opt.value)}
              className={`px-3 py-1.5 ${
                statusFilter === opt.value
                  ? "bg-app-accent text-app-on-accent font-medium"
                  : "bg-app-surface text-app-ink-muted hover:bg-app-subtle"
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <Select
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value as WorkflowType | "")}
        >
          <option value="">All types</option>
          {Object.entries(WORKFLOW_TYPE_LABELS).map(([val, label]) => (
            <option key={val} value={val}>
              {label}
            </option>
          ))}
        </Select>

        <Input
          type="text"
          placeholder="Search workflows…"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          className="w-52"
        />

        {data ? (
          <span className="text-app-ink-subtle ms-auto text-[13px]">
            {data.total} workflow{data.total !== 1 ? "s" : ""}
          </span>
        ) : null}
      </div>

      {/* Loading stays inside the list so the filters (and the search input
          being typed into) remain mounted while a new filter set loads. */}
      {isLoading ? (
        <LoadingState />
      ) : items.length === 0 ? (
        <EmptyState
          title="No workflows match the current filters"
          description="Clear the filters or save a new workflow to make it available here."
        />
      ) : (
        <div className="border-app-border overflow-x-auto rounded border">
          <table className="w-full text-sm">
            <thead className="bg-app-subtle">
              <tr className="text-app-ink-subtle text-start text-[13px] font-semibold">
                <th className="px-4 py-3">Name</th>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Steps</th>
                <th className="px-4 py-3">Uses</th>
                <th className="px-4 py-3">Role scope</th>
                <th className="px-4 py-3">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-app-border divide-y">
              {items.map((wf) => (
                <WorkflowRow
                  key={wf.workflow_id}
                  workflow={wf}
                  onArchive={(id) => archiveMutation.mutate(id)}
                  onDelete={(id) => deleteMutation.mutate(id)}
                  isArchiving={
                    archiveMutation.isPending &&
                    archiveMutation.variables === wf.workflow_id
                  }
                  isDeleting={
                    deleteMutation.isPending &&
                    deleteMutation.variables === wf.workflow_id
                  }
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
