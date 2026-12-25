"use client";

import { Button } from "@/components/ui/Button";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  activateAiResponsePolicy,
  createAiResponsePolicy,
  deactivateAiResponsePolicy,
  deleteAiResponsePolicy,
  listAiResponsePolicies,
  listPolicyEvaluationLogs,
  updateAiResponsePolicy,
  type AiResponsePolicyResponse,
} from "@/lib/api/ai-response-policy";
import { getApiErrorMessage } from "@/lib/api/errors";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";
import { isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  CITATION_MODE_LABELS,
  emptyForm,
  policyToForm,
  formToRequest,
  OutcomeChip,
  PolicyStatusBadge,
  type Tab,
  type FormState,
  type PanelState,
} from "@/components/admin/ai-response-policy/policyShared";
import { PolicyForm } from "@/components/admin/ai-response-policy/PolicyForm";
import { PolicyPreviewPanel } from "@/components/admin/ai-response-policy/PolicyPreviewPanel";

export function AdminAIResponsePolicyPage() {
  const { state } = useAuthSession();
  const session = state.status === "authenticated" ? state.session : null;
  const role = session?.role ?? null;
  const isAdmin = role === "owner" || role === "admin";

  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<Tab>("policies");
  const [panel, setPanel] = useState<PanelState>({ kind: "idle" });
  const [formError, setFormError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  // ---------------------------------------------------------------------------
  // Queries
  // ---------------------------------------------------------------------------

  const {
    data: policiesData,
    isLoading: isPoliciesLoading,
    error: policiesError,
  } = useQuery({
    queryKey: queryKeys.aiResponsePolicy.list(),
    queryFn: () => listAiResponsePolicies({ limit: 50, offset: 0 }),
    enabled: isAdmin,
  });

  const {
    data: logsData,
    isLoading: isLogsLoading,
    error: logsError,
  } = useQuery({
    queryKey: queryKeys.aiResponsePolicy.logs(),
    queryFn: () => listPolicyEvaluationLogs({ limit: 50, offset: 0 }),
    enabled: isAdmin && activeTab === "logs",
  });

  // ---------------------------------------------------------------------------
  // Mutations
  // ---------------------------------------------------------------------------

  const createMutation = useMutation({
    mutationFn: createAiResponsePolicy,
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "ai-response-policy.create");
      setPanel({ kind: "idle" });
      setFormError(null);
    },
    onError: (err) => setFormError(getApiErrorMessage(err)),
  });

  const updateMutation = useMutation({
    mutationFn: ({
      policyId,
      payload,
    }: {
      policyId: string;
      payload: Parameters<typeof updateAiResponsePolicy>[1];
    }) => updateAiResponsePolicy(policyId, payload),
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "ai-response-policy.update");
      setPanel({ kind: "idle" });
      setFormError(null);
    },
    onError: (err) => setFormError(getApiErrorMessage(err)),
  });

  const activateMutation = useMutation({
    mutationFn: activateAiResponsePolicy,
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "ai-response-policy.activate");
    },
  });

  const deactivateMutation = useMutation({
    mutationFn: deactivateAiResponsePolicy,
    onSuccess: async () => {
      await invalidateAfterMutation(
        queryClient,
        "ai-response-policy.deactivate",
      );
    },
  });

  const deleteMutation = useMutation({
    mutationFn: deleteAiResponsePolicy,
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "ai-response-policy.delete");
      setDeletingId(null);
    },
    onError: () => setDeletingId(null),
  });

  // ---------------------------------------------------------------------------
  // Guards
  // ---------------------------------------------------------------------------

  if (!isAdmin) return <ForbiddenState />;

  if (isPoliciesLoading) return <LoadingState />;

  if (policiesError) {
    if (isForbiddenError(policiesError)) return <ForbiddenState />;
    return <ErrorState error={policiesError} />;
  }

  // ---------------------------------------------------------------------------
  // Handlers
  // ---------------------------------------------------------------------------

  function handleCreateSubmit(form: FormState) {
    setFormError(null);
    createMutation.mutate(formToRequest(form));
  }

  function handleEditSubmit(policyId: string, form: FormState) {
    setFormError(null);
    updateMutation.mutate({ policyId, payload: formToRequest(form) });
  }

  function handleToggleActive(policy: AiResponsePolicyResponse) {
    if (policy.is_active) {
      deactivateMutation.mutate(policy.policy_id);
    } else {
      activateMutation.mutate(policy.policy_id);
    }
  }

  // ---------------------------------------------------------------------------
  // Render
  // ---------------------------------------------------------------------------

  const policies = policiesData?.items ?? [];

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-app-ink text-xl font-semibold">
            AI Response Policy
          </h1>
          <p className="text-app-ink-subtle mt-1 text-sm">
            Control citation requirements, confidence thresholds, topic
            blocking, and mandatory disclaimers for AI-generated answers.
          </p>
        </div>
        <Button
          onClick={() => {
            setPanel({ kind: "create" });
            setFormError(null);
          }}
          variant="primary"
        >
          New Policy
        </Button>
      </div>

      {/* Tabs */}
      <div className="border-app-border flex gap-4 border-b">
        {(["policies", "logs"] as Tab[]).map((tab) => (
          <button
            key={tab}
            onClick={() => setActiveTab(tab)}
            className={`pb-2 text-sm font-medium capitalize ${
              activeTab === tab
                ? "border-app-border text-app-accent border-b-2"
                : "text-app-ink-subtle hover:text-app-ink"
            }`}
          >
            {tab === "policies"
              ? `Policies (${policies.length})`
              : "Decision Logs"}
          </button>
        ))}
      </div>

      {/* Inline panel */}
      {(panel.kind === "create" ||
        panel.kind === "edit" ||
        panel.kind === "preview") && (
        <div className="border-app-border bg-app-surface rounded border p-6">
          <h2 className="text-app-ink mb-4 text-base font-semibold">
            {panel.kind === "create"
              ? "Create Policy"
              : panel.kind === "edit"
                ? `Edit: ${panel.policy.policy_name}`
                : `Test: ${panel.policy.policy_name}`}
          </h2>
          {panel.kind === "create" && (
            <PolicyForm
              initial={emptyForm()}
              onSubmit={handleCreateSubmit}
              onCancel={() => setPanel({ kind: "idle" })}
              isPending={createMutation.isPending}
              error={formError}
            />
          )}
          {panel.kind === "edit" && (
            <PolicyForm
              initial={policyToForm(panel.policy)}
              onSubmit={(form) =>
                handleEditSubmit(panel.policy.policy_id, form)
              }
              onCancel={() => setPanel({ kind: "idle" })}
              isPending={updateMutation.isPending}
              error={formError}
            />
          )}
          {panel.kind === "preview" && (
            <PolicyPreviewPanel policy={panel.policy} />
          )}
          {panel.kind === "preview" && (
            <div className="mt-4 border-t pt-4">
              <button
                onClick={() => setPanel({ kind: "idle" })}
                className="app-focus text-app-ink-subtle hover:text-app-ink rounded text-sm"
              >
                Close
              </button>
            </div>
          )}
        </div>
      )}

      {/* Policies tab */}
      {activeTab === "policies" && (
        <div>
          {policies.length === 0 ? (
            <EmptyState
              title="No policies yet"
              description="Create an AI response policy to control how answers are generated and delivered."
            />
          ) : (
            <div className="border-app-border overflow-x-auto rounded border">
              <table className="divide-app-border min-w-full divide-y text-sm">
                <thead className="bg-app-subtle">
                  <tr>
                    <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                      Name
                    </th>
                    <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                      Status
                    </th>
                    <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                      Citation Mode
                    </th>
                    <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                      Min. Confidence
                    </th>
                    <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                      Blocked Topics
                    </th>
                    <th className="text-app-ink-muted px-4 py-3 text-end font-medium">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-app-border bg-app-surface divide-y">
                  {policies.map((policy) => (
                    <tr key={policy.policy_id}>
                      <td className="text-app-ink px-4 py-3 font-medium">
                        {policy.policy_name}
                        {policy.description && (
                          <p className="text-app-ink-subtle text-[13px] font-normal">
                            {policy.description}
                          </p>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <PolicyStatusBadge isActive={policy.is_active} />
                      </td>
                      <td className="text-app-ink-muted px-4 py-3">
                        {CITATION_MODE_LABELS[policy.citation_mode]}
                      </td>
                      <td className="text-app-ink-muted px-4 py-3">
                        {policy.min_confidence_threshold !== null
                          ? `≥ ${policy.min_confidence_threshold}`
                          : "—"}
                      </td>
                      <td className="text-app-ink-muted px-4 py-3">
                        {policy.blocked_topics.length > 0
                          ? policy.blocked_topics.slice(0, 3).join(", ") +
                            (policy.blocked_topics.length > 3
                              ? ` +${policy.blocked_topics.length - 3}`
                              : "")
                          : "—"}
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex items-center justify-end gap-2">
                          <button
                            onClick={() =>
                              setPanel({ kind: "preview", policy })
                            }
                            className="app-focus text-app-accent rounded text-sm hover:underline"
                          >
                            Test
                          </button>
                          <button
                            onClick={() => {
                              setPanel({ kind: "edit", policy });
                              setFormError(null);
                            }}
                            className="app-focus text-app-ink-muted rounded text-sm hover:underline"
                          >
                            Edit
                          </button>
                          <button
                            onClick={() => handleToggleActive(policy)}
                            disabled={
                              activateMutation.isPending ||
                              deactivateMutation.isPending
                            }
                            className={`text-xs font-medium ${
                              policy.is_active
                                ? "text-app-warning hover:underline"
                                : "text-app-success hover:underline"
                            } disabled:opacity-50`}
                          >
                            {policy.is_active ? "Deactivate" : "Activate"}
                          </button>
                          {!policy.is_active && (
                            <>
                              {deletingId === policy.policy_id ? (
                                <span className="text-app-danger text-[13px]">
                                  Deleting…
                                </span>
                              ) : (
                                <button
                                  onClick={() => {
                                    setDeletingId(policy.policy_id);
                                    deleteMutation.mutate(policy.policy_id);
                                  }}
                                  className="app-focus text-app-danger rounded text-sm hover:underline"
                                >
                                  Delete
                                </button>
                              )}
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Logs tab */}
      {activeTab === "logs" && (
        <div>
          {isLogsLoading && <LoadingState />}
          {logsError && <ErrorState error={logsError} />}
          {!isLogsLoading && !logsError && (
            <>
              {(logsData?.items ?? []).length === 0 ? (
                <EmptyState
                  title="No policy decisions logged"
                  description="Policy decision records appear here after a policy is activated and chat requests are evaluated against it."
                />
              ) : (
                <div className="border-app-border overflow-x-auto rounded border">
                  <table className="divide-app-border min-w-full divide-y text-sm">
                    <thead className="bg-app-subtle">
                      <tr>
                        <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                          Time
                        </th>
                        <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                          Outcome
                        </th>
                        <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                          Question Preview
                        </th>
                        <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                          Confidence
                        </th>
                        <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                          Citations
                        </th>
                        <th className="text-app-ink-muted px-4 py-3 text-start font-medium">
                          Rules
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-app-border bg-app-surface divide-y">
                      {logsData!.items.map((log) => (
                        <tr key={log.log_id}>
                          <td className="text-app-ink-subtle px-4 py-3 whitespace-nowrap">
                            {new Date(log.created_at).toLocaleString()}
                          </td>
                          <td className="px-4 py-3">
                            <OutcomeChip outcome={log.outcome} />
                          </td>
                          <td className="text-app-ink max-w-xs truncate px-4 py-3">
                            {log.question_preview ?? "—"}
                          </td>
                          <td className="text-app-ink-muted px-4 py-3">
                            {log.confidence_score !== null
                              ? log.confidence_score.toFixed(2)
                              : "—"}
                          </td>
                          <td className="text-app-ink-muted px-4 py-3">
                            {log.citation_count ?? "—"}
                          </td>
                          <td className="text-app-ink-muted px-4 py-3">
                            {log.violated_rules.length > 0
                              ? log.violated_rules.join(", ")
                              : log.warning_flags.length > 0
                                ? log.warning_flags.join(", ")
                                : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
