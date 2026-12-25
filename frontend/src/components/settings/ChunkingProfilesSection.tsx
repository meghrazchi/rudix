"use client";

import { Button } from "@/components/ui/Button";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { zodResolver } from "@hookform/resolvers/zod";
import { Cpu, FlaskConical, Layers3, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createChunkingProfile,
  getChunkingStrategyCatalog,
  listChunkingProfiles,
  previewChunkingProfile,
  setDefaultChunkingProfile,
  updateChunkingProfile,
} from "@/lib/api/chunking-profiles";
import { queryKeys } from "@/lib/api/query";
import { chunkingProfileConfigSchema } from "@/lib/schemas/chunking-profiles";
import { useAuthSession } from "@/lib/use-auth-session";

const chunkingProfileEditorSchema = z
  .object({
    name: z.string().trim().min(1, "Profile name is required.").max(100),
    strategy: z.string().trim().min(1, "Strategy is required."),
    chunk_size_tokens: z.coerce
      .number()
      .int()
      .min(100, "Chunk size must be at least 100 tokens.")
      .max(4000, "Chunk size must be 4000 tokens or fewer."),
    chunk_overlap_tokens: z.coerce
      .number()
      .int()
      .min(0, "Overlap cannot be negative.")
      .max(2000, "Overlap must be 2000 tokens or fewer."),
    language: z.string().trim().max(32).optional(),
    min_tokens: z
      .union([z.literal(""), z.coerce.number().int().min(1).max(500)])
      .optional(),
  })
  .superRefine((value, ctx) => {
    if (value.chunk_overlap_tokens >= value.chunk_size_tokens) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: "Overlap must be smaller than chunk size.",
        path: ["chunk_overlap_tokens"],
      });
    }
  });

const chunkingPreviewFormSchema = z.object({
  sample_text: z
    .string()
    .trim()
    .min(1, "Add sample text to preview chunking output.")
    .max(20_000, "Preview sample must be 20,000 characters or fewer."),
  file_type: z.enum(["txt", "md", "pdf", "docx"]),
});

type ChunkingProfileEditorFormValues = z.input<
  typeof chunkingProfileEditorSchema
>;
type ChunkingProfileEditorValues = z.output<typeof chunkingProfileEditorSchema>;
type ChunkingPreviewValues = z.infer<typeof chunkingPreviewFormSchema>;
type FeedbackState = { tone: "success" | "error"; message: string } | null;

const DEFAULT_PROFILE_NAME = "Organization Default";
const DEFAULT_PREVIEW_SAMPLE = `Employee Handbook

Annual Leave
Employees accrue annual leave monthly. Managers approve leave requests in the HR portal.

Sick Leave
Sick leave may be used for illness, medical appointments, or dependent care.

Escalations
Questions about leave policy should be directed to People Operations.`;

function asNullableString(value: string | undefined): string | null {
  const trimmed = value?.trim();
  return trimmed ? trimmed : null;
}

function asNullableNumber(
  value: ChunkingProfileEditorValues["min_tokens"],
): number | null {
  return typeof value === "number" ? value : null;
}

function isAdminLike(role: string | null | undefined): boolean {
  return role === "owner" || role === "admin";
}

function saveFeedbackClass(tone: "success" | "error"): string {
  return tone === "success"
    ? "rounded-lg border border-app-success bg-app-success-soft px-3 py-2 text-sm text-app-success"
    : "rounded-lg border border-app-danger bg-app-danger-soft px-3 py-2 text-sm text-app-danger";
}

export function ChunkingProfilesSection() {
  const { state } = useAuthSession();
  const queryClient = useQueryClient();
  const role = state.session?.role ?? null;
  const isAdmin = isAdminLike(role);
  const [saveFeedback, setSaveFeedback] = useState<FeedbackState>(null);
  const [previewFeedback, setPreviewFeedback] = useState<FeedbackState>(null);

  const editorForm = useForm<
    ChunkingProfileEditorFormValues,
    undefined,
    ChunkingProfileEditorValues
  >({
    resolver: zodResolver(chunkingProfileEditorSchema),
    defaultValues: {
      name: DEFAULT_PROFILE_NAME,
      strategy: "adaptive_hybrid",
      chunk_size_tokens: 700,
      chunk_overlap_tokens: 120,
      language: "",
      min_tokens: "",
    },
    mode: "onSubmit",
  });

  const previewForm = useForm<ChunkingPreviewValues>({
    resolver: zodResolver(chunkingPreviewFormSchema),
    defaultValues: {
      sample_text: DEFAULT_PREVIEW_SAMPLE,
      file_type: "txt",
    },
    mode: "onSubmit",
  });

  const strategiesQuery = useQuery({
    queryKey: queryKeys.admin.chunkingStrategies,
    queryFn: getChunkingStrategyCatalog,
    enabled: isAdmin,
    retry: false,
  });

  const profilesQuery = useQuery({
    queryKey: queryKeys.admin.chunkingProfiles,
    queryFn: listChunkingProfiles,
    enabled:
      isAdmin &&
      Boolean(strategiesQuery.data?.feature_chunking_profiles_enabled),
    retry: false,
  });

  const defaultProfile = useMemo(
    () =>
      profilesQuery.data?.profiles.find((profile) => profile.is_default) ??
      null,
    [profilesQuery.data],
  );

  const selectedStrategy = editorForm.watch("strategy");
  const strategyInfo = useMemo(
    () =>
      strategiesQuery.data?.strategies.find(
        (strategy) => strategy.name === selectedStrategy,
      ) ?? null,
    [selectedStrategy, strategiesQuery.data],
  );

  useEffect(() => {
    const fallbackConfig = strategiesQuery.data?.default_config;
    if (!fallbackConfig) {
      return;
    }

    if (defaultProfile) {
      editorForm.reset({
        name: defaultProfile.name,
        strategy: defaultProfile.config.strategy,
        chunk_size_tokens: defaultProfile.config.chunk_size_tokens,
        chunk_overlap_tokens: defaultProfile.config.chunk_overlap_tokens,
        language: defaultProfile.config.language ?? "",
        min_tokens: defaultProfile.config.min_tokens ?? "",
      });
      return;
    }

    editorForm.reset({
      name: DEFAULT_PROFILE_NAME,
      strategy: fallbackConfig.strategy,
      chunk_size_tokens: fallbackConfig.chunk_size_tokens,
      chunk_overlap_tokens: fallbackConfig.chunk_overlap_tokens,
      language: fallbackConfig.language ?? "",
      min_tokens: fallbackConfig.min_tokens ?? "",
    });
  }, [defaultProfile, editorForm, strategiesQuery.data]);

  const saveMutation = useMutation({
    mutationFn: async (values: ChunkingProfileEditorValues) => {
      const config = chunkingProfileConfigSchema.parse({
        strategy: values.strategy,
        chunk_size_tokens: values.chunk_size_tokens,
        chunk_overlap_tokens: values.chunk_overlap_tokens,
        language: asNullableString(values.language),
        min_tokens: asNullableNumber(values.min_tokens),
        strategy_options: {},
      });

      if (defaultProfile) {
        return updateChunkingProfile(defaultProfile.profile_id, {
          name: values.name,
          config,
          set_as_default: true,
        });
      }

      return createChunkingProfile({
        name: values.name,
        config,
        set_as_default: true,
      });
    },
    onSuccess: async () => {
      setSaveFeedback({
        tone: "success",
        message: "Default chunking profile saved.",
      });
      await queryClient.invalidateQueries({
        queryKey: queryKeys.admin.chunkingProfiles,
      });
    },
    onError: (error) => {
      setSaveFeedback({
        tone: "error",
        message: getApiErrorMessage(error),
      });
    },
  });

  const previewMutation = useMutation({
    mutationFn: async (values: ChunkingPreviewValues) => {
      const configValues =
        editorForm.getValues() as ChunkingProfileEditorValues;
      return previewChunkingProfile({
        config: {
          strategy: configValues.strategy,
          chunk_size_tokens: configValues.chunk_size_tokens,
          chunk_overlap_tokens: configValues.chunk_overlap_tokens,
          language: asNullableString(configValues.language),
          min_tokens: asNullableNumber(configValues.min_tokens),
          strategy_options: {},
        },
        sample_text: values.sample_text,
        file_type: values.file_type,
      });
    },
    onSuccess: () => {
      setPreviewFeedback(null);
    },
    onError: (error) => {
      setPreviewFeedback({
        tone: "error",
        message: getApiErrorMessage(error),
      });
    },
  });

  const setDefaultMutation = useMutation({
    mutationFn: (profileId: string) => setDefaultChunkingProfile(profileId),
    onSuccess: async () => {
      setSaveFeedback({
        tone: "success",
        message: "Organization default profile updated.",
      });
      await queryClient.invalidateQueries({
        queryKey: queryKeys.admin.chunkingProfiles,
      });
    },
    onError: (error) => {
      setSaveFeedback({
        tone: "error",
        message: getApiErrorMessage(error),
      });
    },
  });

  return (
    <section
      className="border-app-border bg-app-surface rounded-lg border p-6"
      aria-label="Chunking profiles section"
    >
      <div className="mb-6 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Layers3 size={20} className="text-app-accent" aria-hidden="true" />
          <div>
            <h2 className="text-app-ink text-lg font-semibold">
              Chunking Profiles
            </h2>
            <p className="text-app-ink-muted text-sm">
              Configure the organization default chunking strategy and preview
              chunk behavior before re-indexing documents.
            </p>
          </div>
        </div>
        {strategiesQuery.data &&
        !strategiesQuery.data.feature_chunking_profiles_enabled ? (
          <span className="text-app-ink-muted text-[13px] font-semibold">
            Feature disabled
          </span>
        ) : null}
      </div>

      {state.status === "loading" ? (
        <LoadingState compact title="Loading session..." />
      ) : !isAdmin ? (
        <ForbiddenState
          compact
          title="Chunking profiles restricted"
          description="Chunking profile configuration is available to owner/admin roles only."
          backHref="/dashboard"
          backLabel="Back to dashboard"
        />
      ) : strategiesQuery.isLoading ? (
        <LoadingState compact title="Loading chunking strategy catalog..." />
      ) : strategiesQuery.isError ? (
        <ErrorState
          compact
          error={strategiesQuery.error}
          description={getApiErrorMessage(strategiesQuery.error)}
          onRetry={() => {
            void strategiesQuery.refetch();
          }}
        />
      ) : !strategiesQuery.data ? (
        <EmptyState
          compact
          title="Chunking strategy catalog unavailable."
          description="No chunking strategy data was returned by the API."
        />
      ) : (
        <div className="space-y-6">
          <div className="grid gap-3 lg:grid-cols-3">
            {strategiesQuery.data.strategies.map((strategy) => {
              const isSelected = strategy.name === selectedStrategy;
              return (
                <article
                  key={strategy.name}
                  className={`rounded-lg border p-4 ${
                    isSelected
                      ? "border-app-accent bg-app-subtle"
                      : "border-app-border bg-app-surface"
                  }`}
                >
                  <div className="mb-2 flex items-start justify-between gap-3">
                    <div>
                      <h3 className="text-app-ink text-sm font-semibold">
                        {strategy.display_name}
                      </h3>
                      <p className="text-app-ink-muted font-mono text-[13px]">
                        {strategy.name}
                      </p>
                    </div>
                    {isSelected ? (
                      <span className="text-app-on-accent text-[13px] font-semibold">
                        Selected
                      </span>
                    ) : null}
                  </div>
                  <p className="text-app-ink text-sm">{strategy.description}</p>
                  <p className="text-app-ink-muted mt-3 text-[13px] font-semibold">
                    Best for
                  </p>
                  <p className="text-app-ink mt-1 text-[13px]">
                    {strategy.suitable_for.join(", ")}
                  </p>
                </article>
              );
            })}
          </div>

          <div className="grid gap-6 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,0.8fr)]">
            <div className="border-app-border bg-app-surface space-y-4 rounded-lg border p-5">
              <div className="flex items-center gap-2">
                <Cpu size={18} className="text-app-accent" aria-hidden="true" />
                <h3 className="text-app-ink text-base font-semibold">
                  Default profile editor
                </h3>
              </div>
              <p className="text-app-ink-muted text-sm">
                Safe editable fields mirror the backend constraints. Advanced
                strategy options remain deployment-controlled.
              </p>

              {!strategiesQuery.data.feature_chunking_profiles_enabled ? (
                <div className="border-app-border bg-app-surface text-app-ink rounded-lg border px-4 py-4 text-sm">
                  Chunking profiles are turned off for this deployment. Review
                  the strategy catalog and defaults here, then enable
                  `FEATURE_ENABLE_CHUNKING_PROFILES` to persist organization
                  overrides.
                </div>
              ) : profilesQuery.isLoading ? (
                <LoadingState
                  compact
                  title="Loading organization profiles..."
                />
              ) : profilesQuery.isError ? (
                <ErrorState
                  compact
                  error={profilesQuery.error}
                  description={getApiErrorMessage(profilesQuery.error)}
                  onRetry={() => {
                    void profilesQuery.refetch();
                  }}
                />
              ) : (
                <form
                  className="space-y-4"
                  onSubmit={(event) => {
                    event.preventDefault();
                    setSaveFeedback(null);
                    // mutate (not mutateAsync): failures are reported via
                    // onError and must not escape as unhandled rejections.
                    void editorForm.handleSubmit((values) => {
                      saveMutation.mutate(values);
                    })(event);
                  }}
                >
                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="space-y-1">
                      <label
                        htmlFor="chunking-profile-name"
                        className="text-app-ink text-[13px] font-semibold"
                      >
                        Profile Name
                      </label>
                      <Input
                        id="chunking-profile-name"
                        {...editorForm.register("name")}
                      />
                      {editorForm.formState.errors.name ? (
                        <p role="alert" className="text-app-danger text-[13px]">
                          {editorForm.formState.errors.name.message}
                        </p>
                      ) : null}
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor="chunking-strategy"
                        className="text-app-ink text-[13px] font-semibold"
                      >
                        Strategy
                      </label>
                      <Select
                        id="chunking-strategy"
                        {...editorForm.register("strategy")}
                      >
                        {strategiesQuery.data.strategies.map((strategy) => (
                          <option key={strategy.name} value={strategy.name}>
                            {strategy.display_name}
                          </option>
                        ))}
                      </Select>
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor="chunk-size-tokens"
                        className="text-app-ink text-[13px] font-semibold"
                      >
                        Chunk Size Tokens
                      </label>
                      <Input
                        id="chunk-size-tokens"
                        type="number"
                        min={100}
                        max={4000}
                        {...editorForm.register("chunk_size_tokens")}
                      />
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor="chunk-overlap-tokens"
                        className="text-app-ink text-[13px] font-semibold"
                      >
                        Overlap Tokens
                      </label>
                      <Input
                        id="chunk-overlap-tokens"
                        type="number"
                        min={0}
                        max={2000}
                        {...editorForm.register("chunk_overlap_tokens")}
                      />
                      {editorForm.formState.errors.chunk_overlap_tokens ? (
                        <p role="alert" className="text-app-danger text-[13px]">
                          {
                            editorForm.formState.errors.chunk_overlap_tokens
                              .message
                          }
                        </p>
                      ) : null}
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor="chunk-language"
                        className="text-app-ink text-[13px] font-semibold"
                      >
                        Language Hint
                      </label>
                      <Input
                        id="chunk-language"
                        {...editorForm.register("language")}
                        placeholder="Optional ISO code, e.g. en"
                      />
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor="chunk-min-tokens"
                        className="text-app-ink text-[13px] font-semibold"
                      >
                        Minimum Tokens
                      </label>
                      <Input
                        id="chunk-min-tokens"
                        type="number"
                        min={1}
                        max={500}
                        {...editorForm.register("min_tokens")}
                        placeholder="Optional"
                      />
                    </div>
                  </div>

                  <div className="border-app-border bg-app-surface text-app-ink rounded-lg border px-4 py-3 text-sm">
                    <p className="text-app-ink font-semibold">
                      Explainable defaults
                    </p>
                    <p className="mt-1">
                      System default:{" "}
                      <span className="font-semibold">
                        {strategiesQuery.data.default_config.strategy}
                      </span>{" "}
                      with{" "}
                      {strategiesQuery.data.default_config.chunk_size_tokens}{" "}
                      token chunks and{" "}
                      {strategiesQuery.data.default_config.chunk_overlap_tokens}{" "}
                      tokens of overlap.
                    </p>
                    {strategyInfo ? (
                      <p className="text-app-ink-muted mt-2">
                        {strategyInfo.description}
                      </p>
                    ) : null}
                  </div>

                  {profilesQuery.data &&
                  profilesQuery.data.profiles.length > 0 ? (
                    <div className="border-app-border bg-app-surface rounded-lg border px-4 py-3">
                      <p className="text-app-ink mb-3 text-sm font-semibold">
                        Existing profiles
                      </p>
                      <div className="space-y-2">
                        {profilesQuery.data.profiles.map((profile) => (
                          <div
                            key={profile.profile_id}
                            className="border-app-border flex flex-wrap items-center justify-between gap-3 rounded-lg border px-3 py-3"
                          >
                            <div>
                              <p className="text-app-ink text-sm font-semibold">
                                {profile.name}
                              </p>
                              <p className="text-app-ink-muted text-[13px]">
                                {profile.config.strategy} ·{" "}
                                {profile.config.chunk_size_tokens}/
                                {profile.config.chunk_overlap_tokens}
                              </p>
                            </div>
                            <div className="flex items-center gap-2">
                              {profile.is_default ? (
                                <span className="text-app-on-accent text-[13px] font-semibold">
                                  Default
                                </span>
                              ) : (
                                <Button
                                  disabled={setDefaultMutation.isPending}
                                  onClick={() => {
                                    setDefaultMutation.mutate(
                                      profile.profile_id,
                                    );
                                  }}
                                  size="sm"
                                >
                                  Make default
                                </Button>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : (
                    <EmptyState
                      compact
                      title="No saved chunking profiles yet."
                      description="Saving the editor will create the organization default profile."
                    />
                  )}

                  {saveFeedback ? (
                    <p className={saveFeedbackClass(saveFeedback.tone)}>
                      {saveFeedback.message}
                    </p>
                  ) : null}

                  <div className="flex justify-end">
                    <Button
                      type="submit"
                      disabled={saveMutation.isPending}
                      variant="primary"
                    >
                      {saveMutation.isPending
                        ? "Saving…"
                        : "Save default profile"}
                    </Button>
                  </div>
                </form>
              )}
            </div>

            <div className="border-app-border bg-app-surface space-y-4 rounded-lg border p-5">
              <div className="flex items-center gap-2">
                <FlaskConical
                  size={18}
                  className="text-app-accent"
                  aria-hidden="true"
                />
                <h3 className="text-app-ink text-base font-semibold">
                  Preview current profile
                </h3>
              </div>
              <p className="text-app-ink-muted text-sm">
                Preview returns chunk counts and metadata only. Raw chunk text
                is never included.
              </p>

              <form
                className="space-y-4"
                onSubmit={(event) => {
                  event.preventDefault();
                  setPreviewFeedback(null);
                  void previewForm.handleSubmit((values) => {
                    previewMutation.mutate(values);
                  })(event);
                }}
              >
                <div className="space-y-1">
                  <label
                    htmlFor="chunk-preview-sample"
                    className="text-app-ink text-[13px] font-semibold"
                  >
                    Sample Text
                  </label>
                  <Textarea
                    id="chunk-preview-sample"
                    rows={10}
                    {...previewForm.register("sample_text")}
                  />
                  {previewForm.formState.errors.sample_text ? (
                    <p role="alert" className="text-app-danger text-[13px]">
                      {previewForm.formState.errors.sample_text.message}
                    </p>
                  ) : null}
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor="chunk-preview-file-type"
                    className="text-app-ink text-[13px] font-semibold"
                  >
                    Sample File Type
                  </label>
                  <Select
                    id="chunk-preview-file-type"
                    {...previewForm.register("file_type")}
                  >
                    <option value="txt">TXT</option>
                    <option value="md">Markdown</option>
                    <option value="pdf">PDF</option>
                    <option value="docx">DOCX</option>
                  </Select>
                </div>

                {previewFeedback ? (
                  <p className={saveFeedbackClass(previewFeedback.tone)}>
                    {previewFeedback.message}
                  </p>
                ) : null}

                <div className="flex justify-end">
                  <Button type="submit" disabled={previewMutation.isPending}>
                    <RefreshCw size={16} aria-hidden="true" />
                    {previewMutation.isPending
                      ? "Previewing…"
                      : "Preview profile"}
                  </Button>
                </div>
              </form>

              {previewMutation.data ? (
                <div className="border-app-border bg-app-surface space-y-4 rounded-lg border p-4">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="border-app-border bg-app-surface rounded-lg border p-3">
                      <p className="text-app-ink-muted text-[13px] font-semibold">
                        Estimated chunk count
                      </p>
                      <p className="text-app-ink mt-1 text-lg font-semibold">
                        {previewMutation.data.chunk_count}
                      </p>
                    </div>
                    <div className="border-app-border bg-app-surface rounded-lg border p-3">
                      <p className="text-app-ink-muted text-[13px] font-semibold">
                        Strategy used
                      </p>
                      <p className="text-app-ink mt-1 text-lg font-semibold">
                        {previewMutation.data.strategy_used}
                      </p>
                    </div>
                    <div className="border-app-border bg-app-surface rounded-lg border p-3">
                      <p className="text-app-ink-muted text-[13px] font-semibold">
                        Average tokens
                      </p>
                      <p className="text-app-ink mt-1 text-lg font-semibold">
                        {previewMutation.data.avg_tokens}
                      </p>
                    </div>
                    <div className="border-app-border bg-app-surface rounded-lg border p-3">
                      <p className="text-app-ink-muted text-[13px] font-semibold">
                        Max tokens
                      </p>
                      <p className="text-app-ink mt-1 text-lg font-semibold">
                        {previewMutation.data.max_tokens}
                      </p>
                    </div>
                    <div className="border-app-border bg-app-surface rounded-lg border p-3">
                      <p className="text-app-ink-muted text-[13px] font-semibold">
                        Overlap
                      </p>
                      <p className="text-app-ink mt-1 text-lg font-semibold">
                        {
                          editorForm.getValues("chunk_overlap_tokens") as
                            | number
                            | ""
                            | undefined
                        }
                      </p>
                    </div>
                    <div className="border-app-border bg-app-surface rounded-lg border p-3">
                      <p className="text-app-ink-muted text-[13px] font-semibold">
                        Reason codes
                      </p>
                      <p className="text-app-ink mt-1 text-sm font-semibold">
                        {previewMutation.data.reason_codes.length > 0
                          ? previewMutation.data.reason_codes.join(", ")
                          : "Configured strategy"}
                      </p>
                    </div>
                  </div>

                  {previewMutation.data.warnings.length > 0 ? (
                    <div className="border-app-warning bg-app-warning-soft text-app-warning rounded-lg border px-3 py-3 text-sm">
                      <p className="font-semibold">Warnings</p>
                      <ul className="mt-2 list-disc space-y-1 ps-4">
                        {previewMutation.data.warnings.map((warning) => (
                          <li key={warning}>{warning}</li>
                        ))}
                      </ul>
                    </div>
                  ) : null}

                  <div className="space-y-2">
                    <p className="text-app-ink text-sm font-semibold">
                      Sample chunk metadata
                    </p>
                    <div className="space-y-2">
                      {previewMutation.data.sample_chunks.map((chunk) => (
                        <div
                          key={`${chunk.chunk_index}:${chunk.chunk_level}`}
                          className="border-app-border text-app-ink rounded-lg border px-3 py-3 text-sm"
                        >
                          <div className="text-app-ink-muted flex flex-wrap items-center gap-2 text-[13px] font-semibold">
                            <span>Chunk #{chunk.chunk_index}</span>
                            <span>{chunk.token_count} tokens</span>
                            <span>Level {chunk.chunk_level}</span>
                            {chunk.is_parent ? (
                              <span className="bg-app-accent text-app-on-accent rounded px-1.5 py-0.5 text-[13px]">
                                Parent
                              </span>
                            ) : null}
                          </div>
                          <p className="text-app-ink mt-1 text-sm">
                            {chunk.section_path ?? "No section path"}
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
