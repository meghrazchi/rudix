"use client";

import { Input, Textarea } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import {
  Eye,
  FileText,
  GitBranch,
  History,
  Play,
  RotateCcw,
  Save,
  Send,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createPromptTemplateDraft,
  getPromptTemplate,
  listPromptTemplateEvalResults,
  listPromptTemplates,
  previewPromptTemplate,
  publishPromptTemplateVersion,
  rollbackPromptTemplate,
  submitPromptTemplateVersionForReview,
  updatePromptTemplateVersion,
} from "@/lib/api/prompt-templates";
import { queryKeys } from "@/lib/api/query";
import type {
  PromptTemplate,
  PromptTemplateKey,
  PromptTemplatePreview,
  PromptTemplateVariable,
  PromptTemplateVersion,
} from "@/lib/schemas/prompt-templates";
import { promptTemplateVariableSchema } from "@/lib/schemas/prompt-templates";
import { useAuthSession } from "@/lib/use-auth-session";

type Feedback = { tone: "success" | "error"; message: string } | null;

const TEMPLATE_LABELS: Record<PromptTemplateKey, string> = {
  answer_generation: "Answer generation",
  summarization: "Summarization",
  comparison: "Comparison",
  citation_validation: "Citation validation",
  agent_planning: "Agent planning",
};

function isAdminLike(role: string | null | undefined): boolean {
  return role === "owner" || role === "admin";
}

function feedbackClass(tone: "success" | "error"): string {
  return tone === "success"
    ? "rounded-lg border border-app-success bg-app-success-soft px-3 py-2 text-sm text-app-success"
    : "rounded-lg border border-app-danger bg-app-danger-soft px-3 py-2 text-sm text-app-danger";
}

function stateClass(state: string): string {
  if (state === "published") {
    return "border-app-success bg-app-success-soft text-app-success";
  }
  if (state === "review") {
    return "border-app-warning bg-app-warning-soft text-app-warning";
  }
  return "border-app-border bg-app-subtle text-app-ink";
}

function formatJson(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function parseJson<T>(value: string, label: string): T {
  try {
    return JSON.parse(value) as T;
  } catch {
    throw new Error(`${label} must be valid JSON.`);
  }
}

function parseVariables(
  value: string,
  label: string,
): PromptTemplateVariable[] {
  const parsed = parseJson<unknown>(value, label);
  const result = promptTemplateVariableSchema.array().safeParse(parsed);
  if (!result.success) {
    throw new Error(`${label} must be an array of variable definitions.`);
  }
  return result.data;
}

function formatDate(value: string | null): string {
  if (!value) return "Not published";
  try {
    return new Date(value).toLocaleString();
  } catch {
    return value;
  }
}

function metricValue(summary: Record<string, unknown> | null): string {
  if (!summary) return "No summary";
  const value = summary.overall_score ?? summary.answer_relevance_score;
  if (typeof value === "number") return value.toFixed(2);
  return "Summary ready";
}

function TemplateListItem({
  template,
  selected,
  onSelect,
}: {
  template: PromptTemplate;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={[
        "w-full rounded-lg border px-4 py-3 text-start transition-colors",
        selected
          ? "border-app-accent bg-app-subtle"
          : "border-app-border bg-app-surface hover:bg-app-subtle",
      ].join(" ")}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-app-ink text-sm font-semibold">
            {TEMPLATE_LABELS[template.template_key]}
          </p>
          <p className="text-app-ink-muted mt-1 line-clamp-2 text-[13px]">
            {template.description}
          </p>
        </div>
        <span className="text-app-ink shrink-0 text-[13px] font-semibold">
          v{template.active_version_number ?? "-"}
        </span>
      </div>
      <p className="text-app-ink-muted mt-2 text-[13px]">
        {template.eval_run_count} eval runs on active version
      </p>
    </button>
  );
}

function VersionTimeline({
  versions,
  selectedVersionNumber,
  onSelect,
  onRollback,
  isRollingBack,
}: {
  versions: PromptTemplateVersion[];
  selectedVersionNumber: number | null;
  onSelect: (versionNumber: number) => void;
  onRollback: (versionNumber: number) => void;
  isRollingBack: boolean;
}) {
  if (versions.length === 0) {
    return <EmptyState compact title="No versions found." description="" />;
  }

  return (
    <div className="space-y-2">
      {versions.map((version) => (
        <div
          key={version.version_id}
          className={[
            "rounded-lg border px-3 py-3",
            selectedVersionNumber === version.version_number
              ? "border-app-accent bg-app-subtle"
              : "border-app-border bg-app-surface",
          ].join(" ")}
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <button
              type="button"
              onClick={() => onSelect(version.version_number)}
              className="app-focus rounded text-start"
            >
              <span className="text-app-ink text-sm font-semibold">
                Version {version.version_number}
              </span>
              {version.is_active ? (
                <span className="text-app-on-accent ms-2 text-[13px] font-semibold">
                  Active
                </span>
              ) : null}
            </button>
            <span
              className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase ${stateClass(
                version.state,
              )}`}
            >
              {version.state}
            </span>
          </div>
          <p className="text-app-ink-muted mt-1 text-[13px]">
            {formatDate(version.published_at ?? version.created_at)}
            {version.change_note ? ` · ${version.change_note}` : ""}
          </p>
          {version.state === "published" && !version.is_active ? (
            <Button
              disabled={isRollingBack}
              onClick={() => onRollback(version.version_number)}
              size="sm"
              className="mt-2"
            >
              <RotateCcw size={12} aria-hidden="true" />
              Rollback
            </Button>
          ) : null}
        </div>
      ))}
    </div>
  );
}

type ActionTarget = {
  key: PromptTemplateKey;
  versionNumber: number;
  changeNote: string | null;
};

export function PromptTemplatesSection() {
  const { state } = useAuthSession();
  const queryClient = useQueryClient();
  const isAdmin = isAdminLike(state.session?.role);
  const [selectedKeyOverride, setSelectedKeyOverride] =
    useState<PromptTemplateKey | null>(null);
  const [selectedVersionNumber, setSelectedVersionNumber] = useState<
    number | null
  >(null);
  const [content, setContent] = useState("");
  const [variablesJson, setVariablesJson] = useState("[]");
  const [schemaJson, setSchemaJson] = useState("{}");
  const [contextJson, setContextJson] = useState("{}");
  const [changeNote, setChangeNote] = useState("");
  const [feedback, setFeedback] = useState<Feedback>(null);
  const [preview, setPreview] = useState<PromptTemplatePreview | null>(null);

  const templatesQuery = useQuery({
    queryKey: queryKeys.promptTemplates.list(),
    queryFn: () => listPromptTemplates(),
    enabled: isAdmin,
    retry: false,
  });
  const selectedKey =
    selectedKeyOverride ?? templatesQuery.data?.items[0]?.template_key ?? null;

  const detailQuery = useQuery({
    queryKey: selectedKey
      ? queryKeys.promptTemplates.detail(selectedKey)
      : queryKeys.promptTemplates.detail("none"),
    queryFn: () => getPromptTemplate(selectedKey as PromptTemplateKey),
    enabled: isAdmin && selectedKey !== null,
    retry: false,
  });

  const versions = useMemo(
    () => detailQuery.data?.versions.items ?? [],
    [detailQuery.data],
  );
  const selectedVersion = useMemo(
    () =>
      versions.find(
        (version) => version.version_number === selectedVersionNumber,
      ) ??
      detailQuery.data?.active_version ??
      versions[0] ??
      null,
    [detailQuery.data?.active_version, selectedVersionNumber, versions],
  );

  /* eslint-disable react-hooks/set-state-in-effect */
  useEffect(() => {
    if (!selectedVersion) return;
    setContent(selectedVersion.content);
    setVariablesJson(formatJson(selectedVersion.variables));
    setSchemaJson(formatJson(selectedVersion.variable_schema));
    setContextJson(formatJson(selectedVersion.preview_context));
    setChangeNote(selectedVersion.change_note ?? "");
    setPreview(null);
    // Feedback is cleared by the user's own selection handlers, not here: a
    // mutation that selects or refetches a version must keep its message.
  }, [selectedVersion]);
  /* eslint-enable react-hooks/set-state-in-effect */

  const evalResultsQuery = useQuery({
    queryKey:
      selectedKey && selectedVersion
        ? queryKeys.promptTemplates.evalResults(
            selectedKey,
            selectedVersion.version_number,
          )
        : queryKeys.promptTemplates.evalResults("none", 0),
    queryFn: () =>
      listPromptTemplateEvalResults(
        selectedKey as PromptTemplateKey,
        (selectedVersion as PromptTemplateVersion).version_number,
      ),
    enabled: isAdmin && selectedKey !== null && selectedVersion !== null,
    retry: false,
  });

  async function invalidatePromptQueries(): Promise<void> {
    await queryClient.invalidateQueries({
      queryKey: queryKeys.promptTemplates.all,
    });
  }

  const actionTarget = (version: PromptTemplateVersion): ActionTarget => ({
    key: selectedKey as PromptTemplateKey,
    versionNumber: version.version_number,
    changeNote: changeNote || null,
  });

  const createDraftMutation = useMutation({
    // Every action receives the clicked selection as variables: a mutation paused
    // while offline must not run against whatever is selected when it resumes.
    mutationFn: (target: ActionTarget) =>
      createPromptTemplateDraft(target.key, {
        source_version_number: target.versionNumber,
        change_note: target.changeNote,
      }),
    onSuccess: async (version) => {
      setFeedback({ tone: "success", message: "Draft version created." });
      setSelectedVersionNumber(version.version_number);
      await invalidatePromptQueries();
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  const updateMutation = useMutation({
    mutationFn: (
      target: ActionTarget & {
        content: string;
        variablesJson: string;
        schemaJson: string;
        contextJson: string;
      },
    ) => {
      const variables = parseVariables(target.variablesJson, "Variables");
      const variableSchema = parseJson<Record<string, unknown>>(
        target.schemaJson,
        "Variable schema",
      );
      const previewContext = parseJson<Record<string, unknown>>(
        target.contextJson,
        "Preview context",
      );
      return updatePromptTemplateVersion(target.key, target.versionNumber, {
        content: target.content,
        variables,
        variable_schema: variableSchema,
        preview_context: previewContext,
        change_note: target.changeNote,
      });
    },
    onSuccess: async () => {
      setFeedback({ tone: "success", message: "Prompt version saved." });
      await invalidatePromptQueries();
    },
    onError: (error) =>
      setFeedback({
        tone: "error",
        message:
          error instanceof Error ? error.message : getApiErrorMessage(error),
      }),
  });

  const reviewMutation = useMutation({
    mutationFn: (target: ActionTarget) =>
      submitPromptTemplateVersionForReview(target.key, target.versionNumber),
    onSuccess: async () => {
      setFeedback({ tone: "success", message: "Version moved to review." });
      await invalidatePromptQueries();
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  const publishMutation = useMutation({
    mutationFn: (target: ActionTarget) =>
      publishPromptTemplateVersion(target.key, target.versionNumber, {
        change_note: target.changeNote,
      }),
    onSuccess: async () => {
      setFeedback({ tone: "success", message: "Prompt version published." });
      await invalidatePromptQueries();
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  const rollbackMutation = useMutation({
    mutationFn: (target: { key: PromptTemplateKey; versionNumber: number }) =>
      rollbackPromptTemplate(target.key, {
        version_number: target.versionNumber,
        change_note: `Rollback to version ${target.versionNumber}`,
      }),
    onSuccess: async (version) => {
      setFeedback({ tone: "success", message: "Prompt rolled back." });
      setSelectedVersionNumber(version.version_number);
      await invalidatePromptQueries();
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  const previewMutation = useMutation({
    mutationFn: () => {
      const variables = parseVariables(variablesJson, "Variables");
      const variableSchema = parseJson<Record<string, unknown>>(
        schemaJson,
        "Variable schema",
      );
      const context = parseJson<Record<string, unknown>>(
        contextJson,
        "Preview context",
      );
      return previewPromptTemplate(selectedKey as PromptTemplateKey, {
        version_number: selectedVersion?.version_number,
        content,
        variables,
        variable_schema: variableSchema,
        context,
      });
    },
    onSuccess: (result) => {
      setPreview(result);
      setFeedback({ tone: "success", message: "Preview rendered." });
    },
    onError: (error) =>
      setFeedback({
        tone: "error",
        message:
          error instanceof Error ? error.message : getApiErrorMessage(error),
      }),
  });

  if (!isAdmin) {
    return (
      <section
        className="border-app-border bg-app-surface rounded-lg border p-6"
        aria-label="Prompt templates section"
      >
        <ForbiddenState
          compact
          title="Prompt templates restricted"
          description="Prompt template management is available to owner/admin roles only."
          backHref="/dashboard"
          backLabel="Back to dashboard"
        />
      </section>
    );
  }

  return (
    <section
      className="border-app-border bg-app-surface rounded-lg border p-6"
      aria-label="Prompt templates section"
    >
      <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <FileText
            size={20}
            className="text-app-accent mt-1"
            aria-hidden="true"
          />
          <div>
            <h2 className="text-app-ink text-lg font-semibold">
              Prompt Templates
            </h2>
            <p className="text-app-ink-muted max-w-3xl text-sm">
              Manage reviewed prompt versions for generation, summarization,
              comparison, citation validation, and agent planning.
            </p>
          </div>
        </div>
        {selectedVersion ? (
          <span
            className={`rounded-full border px-2 py-1 text-xs font-bold uppercase ${stateClass(
              selectedVersion.state,
            )}`}
          >
            {selectedVersion.state}
          </span>
        ) : null}
      </div>

      {templatesQuery.isLoading ? (
        <LoadingState compact title="Loading prompt templates..." />
      ) : templatesQuery.isError ? (
        <ErrorState
          compact
          error={templatesQuery.error}
          description={getApiErrorMessage(templatesQuery.error)}
          onRetry={() => void templatesQuery.refetch()}
        />
      ) : !templatesQuery.data || templatesQuery.data.items.length === 0 ? (
        <EmptyState
          compact
          title="No prompt templates found."
          description="Default prompt templates will be created when the backend is available."
        />
      ) : (
        <div className="grid gap-5 xl:grid-cols-[320px_1fr]">
          <div className="space-y-3">
            {templatesQuery.data.items.map((template) => (
              <TemplateListItem
                key={template.prompt_template_id}
                template={template}
                selected={selectedKey === template.template_key}
                onSelect={() => {
                  setSelectedKeyOverride(template.template_key);
                  setSelectedVersionNumber(null);
                  setFeedback(null);
                }}
              />
            ))}
          </div>

          <div className="space-y-4">
            {detailQuery.isLoading ? (
              <LoadingState compact title="Loading prompt detail..." />
            ) : detailQuery.isError ? (
              <ErrorState
                compact
                error={detailQuery.error}
                description={getApiErrorMessage(detailQuery.error)}
                onRetry={() => void detailQuery.refetch()}
              />
            ) : selectedVersion ? (
              <>
                <div className="border-app-border bg-app-surface rounded-lg border p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <p className="text-app-ink text-base font-semibold">
                        {detailQuery.data?.template.name}
                      </p>
                      <p className="text-app-ink-muted mt-1 text-sm">
                        {detailQuery.data?.template.description}
                      </p>
                      <p className="text-app-ink-muted mt-2 text-[13px]">
                        Active version: v
                        {detailQuery.data?.template.active_version_number ??
                          "-"}{" "}
                        · Selected: v{selectedVersion.version_number}
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        disabled={createDraftMutation.isPending}
                        onClick={() =>
                          createDraftMutation.mutate(
                            actionTarget(selectedVersion),
                          )
                        }
                      >
                        <GitBranch size={14} aria-hidden="true" />
                        New draft
                      </Button>
                      <Button
                        disabled={previewMutation.isPending}
                        onClick={() => previewMutation.mutate()}
                      >
                        <Eye size={14} aria-hidden="true" />
                        Preview
                      </Button>
                    </div>
                  </div>
                  {feedback ? (
                    <p className={`mt-3 ${feedbackClass(feedback.tone)}`}>
                      {feedback.message}
                    </p>
                  ) : null}
                </div>

                <div className="grid gap-4 lg:grid-cols-[1fr_280px]">
                  <div className="space-y-4">
                    <div className="space-y-2">
                      <label
                        htmlFor="prompt-content"
                        className="text-app-ink text-[13px] font-semibold"
                      >
                        Prompt Content
                      </label>
                      <Textarea
                        id="prompt-content"
                        rows={18}
                        value={content}
                        onChange={(event) => setContent(event.target.value)}
                        disabled={selectedVersion.state === "published"}
                        className="font-mono"
                      />
                      {selectedVersion.state === "published" ? (
                        <p className="text-app-ink-muted text-[13px]">
                          Published prompt versions are immutable. Create a
                          draft to make changes.
                        </p>
                      ) : null}
                    </div>

                    <div className="grid gap-4 md:grid-cols-3">
                      <div className="space-y-2">
                        <label
                          htmlFor="prompt-variables"
                          className="text-app-ink text-[13px] font-semibold"
                        >
                          Variables
                        </label>
                        <Textarea
                          id="prompt-variables"
                          rows={9}
                          value={variablesJson}
                          onChange={(event) =>
                            setVariablesJson(event.target.value)
                          }
                          disabled={selectedVersion.state === "published"}
                          className="font-mono"
                        />
                      </div>
                      <div className="space-y-2">
                        <label
                          htmlFor="prompt-schema"
                          className="text-app-ink text-[13px] font-semibold"
                        >
                          Schema
                        </label>
                        <Textarea
                          id="prompt-schema"
                          rows={9}
                          value={schemaJson}
                          onChange={(event) =>
                            setSchemaJson(event.target.value)
                          }
                          disabled={selectedVersion.state === "published"}
                          className="font-mono"
                        />
                      </div>
                      <div className="space-y-2">
                        <label
                          htmlFor="prompt-context"
                          className="text-app-ink text-[13px] font-semibold"
                        >
                          Fake Context
                        </label>
                        <Textarea
                          id="prompt-context"
                          rows={9}
                          value={contextJson}
                          onChange={(event) =>
                            setContextJson(event.target.value)
                          }
                          className="font-mono"
                        />
                      </div>
                    </div>

                    <div className="flex flex-wrap items-end justify-between gap-3">
                      <div className="min-w-[220px] flex-1 space-y-1">
                        <label
                          htmlFor="prompt-change-note"
                          className="text-app-ink text-[13px] font-semibold"
                        >
                          Change Note
                        </label>
                        <Input
                          id="prompt-change-note"
                          value={changeNote}
                          onChange={(event) =>
                            setChangeNote(event.target.value)
                          }
                        />
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {selectedVersion.state !== "published" ? (
                          <Button
                            disabled={updateMutation.isPending}
                            onClick={() =>
                              updateMutation.mutate({
                                ...actionTarget(selectedVersion),
                                content,
                                variablesJson,
                                schemaJson,
                                contextJson,
                              })
                            }
                            variant="primary"
                          >
                            <Save size={14} aria-hidden="true" />
                            Save
                          </Button>
                        ) : null}
                        {selectedVersion.state === "draft" ? (
                          <Button
                            disabled={reviewMutation.isPending}
                            onClick={() =>
                              reviewMutation.mutate(
                                actionTarget(selectedVersion),
                              )
                            }
                          >
                            <Send size={14} aria-hidden="true" />
                            Submit review
                          </Button>
                        ) : null}
                        {selectedVersion.state !== "published" ? (
                          <Button
                            disabled={publishMutation.isPending}
                            onClick={() =>
                              publishMutation.mutate(
                                actionTarget(selectedVersion),
                              )
                            }
                          >
                            <Play size={14} aria-hidden="true" />
                            Publish
                          </Button>
                        ) : null}
                      </div>
                    </div>

                    {preview ? (
                      <div className="border-app-border bg-app-surface space-y-2 rounded-lg border p-4">
                        <p className="text-app-ink text-sm font-semibold">
                          Rendered preview
                        </p>
                        <pre className="bg-app-accent text-app-on-accent max-h-[360px] overflow-auto rounded-lg p-3 text-[13px] whitespace-pre-wrap">
                          {preview.rendered_prompt}
                        </pre>
                      </div>
                    ) : null}
                  </div>

                  <aside className="space-y-4">
                    <div className="border-app-border bg-app-surface rounded-lg border p-4">
                      <div className="mb-3 flex items-center gap-2">
                        <History
                          size={16}
                          className="text-app-accent"
                          aria-hidden="true"
                        />
                        <p className="text-app-ink text-sm font-semibold">
                          Version history
                        </p>
                      </div>
                      <VersionTimeline
                        versions={versions}
                        selectedVersionNumber={selectedVersion.version_number}
                        onSelect={(versionNumber) => {
                          setSelectedVersionNumber(versionNumber);
                          setFeedback(null);
                        }}
                        onRollback={(versionNumber) =>
                          rollbackMutation.mutate({
                            key: selectedKey as PromptTemplateKey,
                            versionNumber,
                          })
                        }
                        isRollingBack={rollbackMutation.isPending}
                      />
                    </div>

                    <div className="border-app-border bg-app-surface rounded-lg border p-4">
                      <p className="text-app-ink mb-3 text-sm font-semibold">
                        Eval impact
                      </p>
                      {evalResultsQuery.isLoading ? (
                        <LoadingState compact title="Loading eval results..." />
                      ) : evalResultsQuery.isError ? (
                        <ErrorState
                          compact
                          error={evalResultsQuery.error}
                          description={getApiErrorMessage(
                            evalResultsQuery.error,
                          )}
                          onRetry={() => void evalResultsQuery.refetch()}
                        />
                      ) : !evalResultsQuery.data ||
                        evalResultsQuery.data.items.length === 0 ? (
                        <EmptyState
                          compact
                          title="No eval runs for this version."
                          description=""
                        />
                      ) : (
                        <div className="space-y-2">
                          {evalResultsQuery.data.items.map((run) => (
                            <div
                              key={run.evaluation_run_id}
                              className="border-app-border rounded-lg border px-3 py-2"
                            >
                              <p className="text-app-ink text-[13px] font-semibold">
                                {run.run_name ?? "Untitled run"}
                              </p>
                              <p className="text-app-ink-muted mt-1 text-[13px]">
                                {run.status} · {metricValue(run.summary)}
                              </p>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </aside>
                </div>
              </>
            ) : (
              <EmptyState
                compact
                title="Select a prompt template."
                description=""
              />
            )}
          </div>
        </div>
      )}
    </section>
  );
}
