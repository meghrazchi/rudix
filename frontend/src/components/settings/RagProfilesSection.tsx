"use client";

import { Button } from "@/components/ui/Button";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Archive,
  ChevronDown,
  ChevronUp,
  RefreshCw,
  Settings2,
} from "lucide-react";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm, type FieldValues } from "react-hook-form";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  archiveRagProfile,
  createRagProfile,
  listRagProfileVersions,
  listRagProfiles,
  rollbackRagProfile,
  setDefaultRagProfile,
  unarchiveRagProfile,
  updateRagProfile,
  type CreateRagProfileRequest,
  type RagProfileConfig,
  type RagProfileResponse,
  type UpdateRagProfileRequest,
} from "@/lib/api/rag-profiles";
import { queryKeys } from "@/lib/api/query";
import {
  ragProfileCreateRequestSchema,
  ragProfileUpdateRequestSchema,
} from "@/lib/schemas/rag-profiles";
import { useAuthSession } from "@/lib/use-auth-session";

type RagProfileFormValues = {
  name?: string;
  description?: string;
  set_as_default?: boolean;
  change_note?: string;
  config?: RagProfileConfig | null;
} & FieldValues;

type FeedbackState = { tone: "success" | "error"; message: string } | null;

function isAdminLike(role: string | null | undefined): boolean {
  return role === "owner" || role === "admin";
}

function feedbackClass(tone: "success" | "error"): string {
  return tone === "success"
    ? "rounded-lg border border-app-success bg-app-success-soft px-3 py-2 text-sm text-app-success"
    : "rounded-lg border border-app-danger bg-app-danger-soft px-3 py-2 text-sm text-app-danger";
}

// ---------------------------------------------------------------------------
// Profile form (create / edit)
// ---------------------------------------------------------------------------

function ProfileForm({
  initial,
  onSave,
  onCancel,
  isSaving,
}: {
  initial?: RagProfileResponse | null;
  onSave: (data: RagProfileFormValues) => void;
  onCancel: () => void;
  isSaving: boolean;
}) {
  const schema = initial
    ? ragProfileUpdateRequestSchema
    : ragProfileCreateRequestSchema;
  const form = useForm<FieldValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      name: initial?.name ?? "",
      description: initial?.description ?? "",
      set_as_default: initial?.is_default ?? false,
      change_note: "",
      config: {
        top_k: initial?.config?.top_k ?? 10,
        rerank_enabled: initial?.config?.rerank_enabled ?? false,
        rerank_provider: initial?.config?.rerank_provider ?? "",
        rerank_model: initial?.config?.rerank_model ?? "",
        rerank_timeout_seconds: initial?.config?.rerank_timeout_seconds ?? "",
        rerank_batch_size: initial?.config?.rerank_batch_size ?? "",
        rerank_input_max_candidates:
          initial?.config?.rerank_input_max_candidates ?? "",
        rerank_max_candidate_chars:
          initial?.config?.rerank_max_candidate_chars ?? "",
        rerank_fallback_behavior:
          initial?.config?.rerank_fallback_behavior ?? "original",
        confidence_threshold: initial?.config?.confidence_threshold ?? 0,
        citation_strictness: initial?.config?.citation_strictness ?? "moderate",
        model_provider: initial?.config?.model_provider ?? "",
        model_name: initial?.config?.model_name ?? "",
        prompt_template: initial?.config?.prompt_template ?? "",
        safety_mode: initial?.config?.safety_mode ?? "standard",
        max_context_tokens: initial?.config?.max_context_tokens ?? "",
      },
    },
    mode: "onSubmit",
  });

  const rerankEnabled = Boolean(form.watch("config.rerank_enabled"));

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        void form.handleSubmit((values) => {
          onSave(values);
        })(e);
      }}
    >
      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-1 md:col-span-2">
          <label
            htmlFor="rag-profile-name"
            className="text-app-ink text-[13px] font-semibold"
          >
            Profile Name
          </label>
          <Input id="rag-profile-name" {...form.register("name")} />
          {form.formState.errors.name ? (
            <p role="alert" className="text-app-danger text-[13px]">
              {String(form.formState.errors.name.message)}
            </p>
          ) : null}
        </div>

        <div className="space-y-1 md:col-span-2">
          <label
            htmlFor="rag-profile-description"
            className="text-app-ink text-[13px] font-semibold"
          >
            Description
          </label>
          <Textarea
            id="rag-profile-description"
            rows={2}
            {...form.register("description")}
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="rag-top-k"
            className="text-app-ink text-[13px] font-semibold"
          >
            Top-K
          </label>
          <Input
            id="rag-top-k"
            type="number"
            min={1}
            max={100}
            {...form.register("config.top_k")}
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="rag-confidence"
            className="text-app-ink text-[13px] font-semibold"
          >
            Confidence Threshold (0–1)
          </label>
          <Input
            id="rag-confidence"
            type="number"
            min={0}
            max={1}
            step={0.05}
            {...form.register("config.confidence_threshold")}
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="rag-citation-strictness"
            className="text-app-ink text-[13px] font-semibold"
          >
            Citation Strictness
          </label>
          <Select
            id="rag-citation-strictness"
            {...form.register("config.citation_strictness")}
          >
            <option value="strict">Strict</option>
            <option value="moderate">Moderate</option>
            <option value="lenient">Lenient</option>
          </Select>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="rag-safety-mode"
            className="text-app-ink text-[13px] font-semibold"
          >
            Safety Mode
          </label>
          <Select id="rag-safety-mode" {...form.register("config.safety_mode")}>
            <option value="strict">Strict</option>
            <option value="standard">Standard</option>
            <option value="permissive">Permissive</option>
          </Select>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="rag-model-provider"
            className="text-app-ink text-[13px] font-semibold"
          >
            Model Provider
          </label>
          <Input
            id="rag-model-provider"
            {...form.register("config.model_provider")}
            placeholder="e.g. openai"
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="rag-model-name"
            className="text-app-ink text-[13px] font-semibold"
          >
            Model Name
          </label>
          <Input
            id="rag-model-name"
            {...form.register("config.model_name")}
            placeholder="e.g. gpt-4o"
          />
        </div>

        <div className="flex items-center gap-3 md:col-span-2">
          <input
            id="rag-rerank-enabled"
            type="checkbox"
            {...form.register("config.rerank_enabled")}
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
          />
          <label
            htmlFor="rag-rerank-enabled"
            className="text-app-ink text-sm font-medium"
          >
            Enable reranking
          </label>
        </div>

        {rerankEnabled ? (
          <div className="grid gap-4 md:col-span-2 md:grid-cols-2">
            <div className="space-y-1">
              <label
                htmlFor="rag-rerank-provider"
                className="text-app-ink text-[13px] font-semibold"
              >
                Rerank Provider
              </label>
              <Input
                id="rag-rerank-provider"
                {...form.register("config.rerank_provider")}
                placeholder="e.g. openai"
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="rag-rerank-model"
                className="text-app-ink text-[13px] font-semibold"
              >
                Rerank Model
              </label>
              <Input
                id="rag-rerank-model"
                {...form.register("config.rerank_model")}
                placeholder="e.g. cross-encoder/ms-marco-MiniLM-L-6-v2"
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="rag-rerank-timeout"
                className="text-app-ink text-[13px] font-semibold"
              >
                Timeout Seconds
              </label>
              <Input
                id="rag-rerank-timeout"
                type="number"
                min={0.1}
                max={120}
                step={0.1}
                {...form.register("config.rerank_timeout_seconds")}
                placeholder="Optional"
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="rag-rerank-batch-size"
                className="text-app-ink text-[13px] font-semibold"
              >
                Batch Size
              </label>
              <Input
                id="rag-rerank-batch-size"
                type="number"
                min={1}
                max={200}
                {...form.register("config.rerank_batch_size")}
                placeholder="Optional"
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="rag-rerank-input-max"
                className="text-app-ink text-[13px] font-semibold"
              >
                Input Max Candidates
              </label>
              <Input
                id="rag-rerank-input-max"
                type="number"
                min={1}
                max={200}
                {...form.register("config.rerank_input_max_candidates")}
                placeholder="Optional"
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="rag-rerank-candidate-chars"
                className="text-app-ink text-[13px] font-semibold"
              >
                Candidate Char Limit
              </label>
              <Input
                id="rag-rerank-candidate-chars"
                type="number"
                min={128}
                max={20_000}
                {...form.register("config.rerank_max_candidate_chars")}
                placeholder="Optional"
              />
            </div>

            <div className="space-y-1 md:col-span-2">
              <label
                htmlFor="rag-rerank-fallback"
                className="text-app-ink text-[13px] font-semibold"
              >
                Fallback Behavior
              </label>
              <Select
                id="rag-rerank-fallback"
                {...form.register("config.rerank_fallback_behavior")}
              >
                <option value="original">Original ranking</option>
                <option value="disabled">Disabled</option>
              </Select>
            </div>
          </div>
        ) : null}

        <div className="space-y-1 md:col-span-2">
          <label
            htmlFor="rag-prompt-template"
            className="text-app-ink text-[13px] font-semibold"
          >
            Prompt Template{" "}
            <span className="text-app-ink-muted font-normal normal-case">
              (optional)
            </span>
          </label>
          <Textarea
            id="rag-prompt-template"
            rows={4}
            {...form.register("config.prompt_template")}
            placeholder="Leave blank to use the system default prompt."
            className="font-mono"
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="rag-max-context"
            className="text-app-ink text-[13px] font-semibold"
          >
            Max Context Tokens
          </label>
          <Input
            id="rag-max-context"
            type="number"
            min={256}
            max={128_000}
            {...form.register("config.max_context_tokens")}
            placeholder="Optional"
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="rag-change-note"
            className="text-app-ink text-[13px] font-semibold"
          >
            Change Note
          </label>
          <Input
            id="rag-change-note"
            {...form.register("change_note")}
            placeholder="Optional note for version history"
          />
        </div>

        <div className="flex items-center gap-3 md:col-span-2">
          <input
            id="rag-set-default"
            type="checkbox"
            {...form.register("set_as_default")}
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
          />
          <label
            htmlFor="rag-set-default"
            className="text-app-ink text-sm font-medium"
          >
            Set as organization default
          </label>
        </div>
      </div>

      <div className="flex justify-end gap-3 pt-2">
        <Button onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={isSaving} variant="primary">
          {isSaving ? "Saving…" : initial ? "Save changes" : "Create profile"}
        </Button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------------------
// Version history panel
// ---------------------------------------------------------------------------

function VersionHistoryPanel({
  profile,
  onRollback,
  isRollingBack,
}: {
  profile: RagProfileResponse;
  onRollback: (versionNumber: number, note: string) => void;
  isRollingBack: boolean;
}) {
  const versionsQuery = useQuery({
    queryKey: queryKeys.ragProfiles.versions(profile.profile_id),
    queryFn: () => listRagProfileVersions(profile.profile_id),
    retry: false,
  });

  if (versionsQuery.isLoading) {
    return <LoadingState compact title="Loading version history…" />;
  }
  if (versionsQuery.isError) {
    return (
      <ErrorState
        compact
        error={versionsQuery.error}
        description={getApiErrorMessage(versionsQuery.error)}
        onRetry={() => void versionsQuery.refetch()}
      />
    );
  }
  const versions = versionsQuery.data?.items ?? [];

  return (
    <div className="space-y-3">
      <p className="text-app-ink text-sm font-semibold">
        Version history — current v{profile.version}
      </p>
      {versions.length === 0 ? (
        <EmptyState
          compact
          title="No version snapshots found."
          description=""
        />
      ) : (
        <div className="space-y-2">
          {versions.map((v) => (
            <div
              key={v.version_id}
              className="border-app-border flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-3"
            >
              <div>
                <p className="text-app-ink text-sm font-semibold">
                  v{v.version_number}
                  {v.version_number === profile.version ? (
                    <span className="text-app-on-accent ms-2 text-[13px] font-semibold">
                      Current
                    </span>
                  ) : null}
                </p>
                <p className="text-app-ink-muted text-[13px]">
                  {new Date(v.created_at).toLocaleString()}
                  {v.change_note ? ` · ${v.change_note}` : ""}
                </p>
              </div>
              {v.version_number !== profile.version ? (
                <Button
                  disabled={isRollingBack}
                  onClick={() =>
                    onRollback(
                      v.version_number,
                      `Rollback to v${v.version_number}`,
                    )
                  }
                  size="sm"
                >
                  <RefreshCw size={12} className="me-1 inline" />
                  Rollback
                </Button>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Profile card
// ---------------------------------------------------------------------------

export function ProfileCard({
  profile,
  isAdmin,
  onEdit,
}: {
  profile: RagProfileResponse;
  isAdmin: boolean;
  onEdit: (p: RagProfileResponse) => void;
}) {
  const queryClient = useQueryClient();
  const [expanded, setExpanded] = useState(false);
  const [feedback, setFeedback] = useState<FeedbackState>(null);

  const setDefaultMutation = useMutation({
    mutationFn: () => setDefaultRagProfile(profile.profile_id),
    onSuccess: async () => {
      setFeedback({ tone: "success", message: "Default profile updated." });
      await queryClient.invalidateQueries({
        queryKey: queryKeys.ragProfiles.all,
      });
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  const archiveMutation = useMutation({
    mutationFn: () =>
      profile.is_archived
        ? unarchiveRagProfile(profile.profile_id)
        : archiveRagProfile(profile.profile_id),
    onSuccess: async () => {
      setFeedback({
        tone: "success",
        message: profile.is_archived
          ? "Profile unarchived."
          : "Profile archived.",
      });
      await queryClient.invalidateQueries({
        queryKey: queryKeys.ragProfiles.all,
      });
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  const rollbackMutation = useMutation({
    mutationFn: ({
      versionNumber,
      note,
    }: {
      versionNumber: number;
      note: string;
    }) =>
      rollbackRagProfile(profile.profile_id, {
        version_number: versionNumber,
        change_note: note,
      }),
    onSuccess: async () => {
      setFeedback({ tone: "success", message: "Profile rolled back." });
      await queryClient.invalidateQueries({
        queryKey: queryKeys.ragProfiles.all,
      });
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  return (
    <article className="border-app-border bg-app-surface rounded-lg border p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-app-ink text-sm font-semibold">{profile.name}</p>
            {profile.is_default ? (
              <span className="text-app-on-accent text-[13px] font-semibold">
                Default
              </span>
            ) : null}
            {profile.is_archived ? (
              <span className="text-app-ink-muted text-[13px] font-semibold">
                Archived
              </span>
            ) : null}
            <span className="text-app-ink-muted text-[13px] font-semibold">
              v{profile.version}
            </span>
          </div>
          {profile.description ? (
            <p className="text-app-ink-muted mt-0.5 text-[13px]">
              {profile.description}
            </p>
          ) : null}
          <p className="text-app-ink-muted mt-1 text-[13px]">
            top_k: {profile.config.top_k ?? 10} · strictness:{" "}
            {profile.config.citation_strictness ?? "moderate"} · safety:{" "}
            {profile.config.safety_mode ?? "standard"}
            {profile.config.rerank_enabled ? " · rerank on" : ""}
          </p>
        </div>

        {isAdmin ? (
          <div className="flex flex-wrap items-center gap-2">
            {!profile.is_default && !profile.is_archived ? (
              <Button
                disabled={setDefaultMutation.isPending}
                onClick={() => setDefaultMutation.mutate()}
                size="sm"
              >
                Make default
              </Button>
            ) : null}
            {!profile.is_archived ? (
              <Button onClick={() => onEdit(profile)} size="sm">
                Edit
              </Button>
            ) : null}
            {!profile.is_default ? (
              <Button
                disabled={archiveMutation.isPending}
                onClick={() => archiveMutation.mutate()}
                size="sm"
                title={profile.is_archived ? "Unarchive" : "Archive"}
              >
                <Archive size={12} />
              </Button>
            ) : null}
            <Button
              onClick={() => setExpanded((v) => !v)}
              size="sm"
              title="Version history"
            >
              {expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
            </Button>
          </div>
        ) : null}
      </div>

      {feedback ? (
        <p className={`mt-3 ${feedbackClass(feedback.tone)}`}>
          {feedback.message}
        </p>
      ) : null}

      {expanded && isAdmin ? (
        <div className="border-app-border mt-4 border-t pt-4">
          <VersionHistoryPanel
            profile={profile}
            onRollback={(versionNumber, note) =>
              rollbackMutation.mutate({ versionNumber, note })
            }
            isRollingBack={rollbackMutation.isPending}
          />
        </div>
      ) : null}
    </article>
  );
}

// ---------------------------------------------------------------------------
// Main section
// ---------------------------------------------------------------------------

export function RagProfilesSection() {
  const { state } = useAuthSession();
  const queryClient = useQueryClient();
  const role = state.session?.role ?? null;
  const isAdmin = isAdminLike(role);

  const [showForm, setShowForm] = useState(false);
  const [editingProfile, setEditingProfile] =
    useState<RagProfileResponse | null>(null);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [feedback, setFeedback] = useState<FeedbackState>(null);

  const profilesQuery = useQuery({
    queryKey: queryKeys.ragProfiles.list({ include_archived: includeArchived }),
    queryFn: () => listRagProfiles({ include_archived: includeArchived }),
    retry: false,
  });

  const createMutation = useMutation({
    mutationFn: (payload: CreateRagProfileRequest) => createRagProfile(payload),
    onSuccess: async () => {
      setFeedback({ tone: "success", message: "RAG profile created." });
      setShowForm(false);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.ragProfiles.all,
      });
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  const updateMutation = useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: UpdateRagProfileRequest;
    }) => updateRagProfile(id, payload),
    onSuccess: async () => {
      setFeedback({ tone: "success", message: "RAG profile updated." });
      setEditingProfile(null);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.ragProfiles.all,
      });
    },
    onError: (error) =>
      setFeedback({ tone: "error", message: getApiErrorMessage(error) }),
  });

  const handleSave = (data: RagProfileFormValues) => {
    // The resolver's parsed output: the schemas require a non-blank name, and
    // the form always supplies the default flag and a config object.
    const values = data as {
      name: string;
      description?: string;
      set_as_default: boolean;
      change_note?: string;
      config: RagProfileConfig;
    };
    if (editingProfile) {
      const payload: UpdateRagProfileRequest = {
        name: values.name,
        description: values.description?.trim() ? values.description : null,
        // The backend replaces the whole config, so keep every stored setting
        // the form does not expose.
        config: { ...editingProfile.config, ...values.config },
        set_as_default: values.set_as_default,
        change_note: values.change_note?.trim() ? values.change_note : null,
      };
      updateMutation.mutate({
        id: editingProfile.profile_id,
        payload,
      });
    } else {
      const payload: CreateRagProfileRequest = {
        name: values.name,
        description: values.description?.trim() ? values.description : null,
        config: values.config,
        set_as_default: values.set_as_default,
        change_note: values.change_note?.trim() ? values.change_note : null,
      };
      createMutation.mutate(payload);
    }
  };

  return (
    <section
      className="border-app-border bg-app-surface rounded-lg border p-6"
      aria-label="RAG profiles section"
    >
      <div className="mb-6 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Settings2 size={20} className="text-app-accent" aria-hidden="true" />
          <div>
            <h2 className="text-app-ink text-lg font-semibold">RAG Profiles</h2>
            <p className="text-app-ink-muted text-sm">
              Configure retrieval, reranking, model, and safety settings.
              Changes are versioned and audited.
            </p>
          </div>
        </div>
        {isAdmin && !showForm && !editingProfile ? (
          <Button
            onClick={() => {
              setShowForm(true);
              setFeedback(null);
            }}
            variant="primary"
          >
            New profile
          </Button>
        ) : null}
      </div>

      {!isAdmin ? (
        <ForbiddenState
          compact
          title="RAG profiles restricted"
          description="RAG profile management is available to owner/admin roles only."
          backHref="/dashboard"
          backLabel="Back to dashboard"
        />
      ) : showForm || editingProfile ? (
        <div className="border-app-border bg-app-surface rounded-lg border p-5">
          <p className="text-app-ink mb-4 text-base font-semibold">
            {editingProfile
              ? `Edit "${editingProfile.name}"`
              : "New RAG Profile"}
          </p>
          {feedback ? (
            <p className={`mb-3 ${feedbackClass(feedback.tone)}`}>
              {feedback.message}
            </p>
          ) : null}
          <ProfileForm
            initial={editingProfile}
            onSave={handleSave}
            onCancel={() => {
              setShowForm(false);
              setEditingProfile(null);
              setFeedback(null);
            }}
            isSaving={createMutation.isPending || updateMutation.isPending}
          />
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <label className="text-app-ink-muted flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={includeArchived}
                onChange={(e) => setIncludeArchived(e.target.checked)}
                className="app-focus accent-app-accent h-4 w-4 shrink-0"
              />
              Show archived profiles
            </label>
          </div>

          {feedback ? (
            <p className={feedbackClass(feedback.tone)}>{feedback.message}</p>
          ) : null}

          {profilesQuery.isLoading ? (
            <LoadingState compact title="Loading RAG profiles…" />
          ) : profilesQuery.isError ? (
            <ErrorState
              compact
              error={profilesQuery.error}
              description={getApiErrorMessage(profilesQuery.error)}
              onRetry={() => void profilesQuery.refetch()}
            />
          ) : !profilesQuery.data || profilesQuery.data.items.length === 0 ? (
            <EmptyState
              compact
              title="No RAG profiles yet."
              description="Create a profile to configure retrieval and generation behavior for this organization."
            />
          ) : (
            <div className="space-y-3">
              {profilesQuery.data.items.map((profile) => (
                <ProfileCard
                  key={profile.profile_id}
                  profile={profile}
                  isAdmin={isAdmin}
                  onEdit={(p) => {
                    setEditingProfile(p);
                    setFeedback(null);
                  }}
                />
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
