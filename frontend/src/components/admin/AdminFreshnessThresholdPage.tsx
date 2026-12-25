"use client";

import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  getFreshnessThresholds,
  patchFreshnessThresholds,
  type FreshnessThresholdsResponse,
} from "@/lib/api/freshness-thresholds";
import { isForbiddenError } from "@/lib/forbidden";

const QUERY_KEY = ["admin", "freshness-thresholds"] as const;

function DaysInput({
  id,
  label,
  description,
  value,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  description: string;
  value: number | null;
  onChange: (v: number | null) => void;
  disabled: boolean;
}) {
  return (
    <div>
      <label
        className="text-app-ink mb-1 block text-sm font-semibold"
        htmlFor={id}
      >
        {label}
      </label>
      <p className="text-app-ink-muted mb-2 text-[13px]">{description}</p>
      <Input
        id={id}
        type="number"
        min={1}
        max={3650}
        disabled={disabled}
        placeholder="Use system default"
        value={value ?? ""}
        onChange={(e) => {
          const raw = e.target.value;
          if (!raw) {
            onChange(null);
          } else {
            const n = parseInt(raw, 10);
            if (!Number.isNaN(n) && n >= 1 && n <= 3650) onChange(n);
          }
        }}
        className="w-40"
      />
    </div>
  );
}

function Toggle({
  id,
  label,
  description,
  value,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  description: string;
  value: boolean;
  onChange: (v: boolean) => void;
  disabled: boolean;
}) {
  return (
    <div className="flex items-start gap-3">
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={value}
        disabled={disabled}
        onClick={() => onChange(!value)}
        className={`relative mt-0.5 inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border-2 border-transparent transition-colors disabled:opacity-50 ${
          value ? "bg-app-accent" : "bg-app-subtle"
        }`}
      >
        <span
          className={`bg-app-surface inline-block h-3.5 w-3.5 transform rounded-full transition-transform ${
            value ? "translate-x-4" : "translate-x-0"
          }`}
        />
      </button>
      <div>
        <label
          htmlFor={id}
          className="text-app-ink block cursor-pointer text-sm font-semibold"
        >
          {label}
        </label>
        <p className="text-app-ink-muted text-[13px]">{description}</p>
      </div>
    </div>
  );
}

function PolicyForm({
  initial,
  onSaved,
}: {
  initial: FreshnessThresholdsResponse;
  onSaved: () => void;
}) {
  const queryClient = useQueryClient();

  const [warnStaleAfterDays, setWarnStaleAfterDays] = useState<number | null>(
    initial.warn_stale_after_days,
  );
  const [warnUnreviewedAfterDays, setWarnUnreviewedAfterDays] = useState<
    number | null
  >(initial.warn_unreviewed_after_days);
  const [autoExcludeDeprecated, setAutoExcludeDeprecated] = useState(
    initial.auto_exclude_deprecated,
  );
  const [autoExcludeExpired, setAutoExcludeExpired] = useState(
    initial.auto_exclude_expired,
  );
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const mutation = useMutation({
    mutationFn: patchFreshnessThresholds,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY });
      setSaved(true);
      setSaveError(null);
      setTimeout(() => setSaved(false), 3000);
      onSaved();
    },
    onError: (err: unknown) => {
      setSaveError(getApiErrorMessage(err));
    },
  });

  const isDirty =
    warnStaleAfterDays !== initial.warn_stale_after_days ||
    warnUnreviewedAfterDays !== initial.warn_unreviewed_after_days ||
    autoExcludeDeprecated !== initial.auto_exclude_deprecated ||
    autoExcludeExpired !== initial.auto_exclude_expired;

  function handleSave() {
    setSaveError(null);
    setSaved(false);
    mutation.mutate({
      warn_stale_after_days: warnStaleAfterDays,
      warn_unreviewed_after_days: warnUnreviewedAfterDays,
      auto_exclude_deprecated: autoExcludeDeprecated,
      auto_exclude_expired: autoExcludeExpired,
    });
  }

  const isSaving = mutation.isPending;

  return (
    <form
      data-testid="freshness-threshold-form"
      onSubmit={(e) => {
        e.preventDefault();
        handleSave();
      }}
      className="space-y-6"
    >
      {/* Stale warning threshold */}
      <section className="border-app-border bg-app-surface space-y-4 rounded-lg border p-5">
        <h2 className="text-app-ink text-sm font-semibold">
          Staleness thresholds
        </h2>
        <DaysInput
          id="warn-stale-days"
          label="Warn stale after (days)"
          description="Days without a review before a document is shown with a 'Stale' warning in answer trust panels. Leave blank to use per-document settings or the system default (90 days)."
          value={warnStaleAfterDays}
          onChange={setWarnStaleAfterDays}
          disabled={isSaving}
        />
        <DaysInput
          id="warn-unreviewed-days"
          label="Warn unreviewed after (days)"
          description="Days since last review before an 'Unreviewed' warning fires on answers citing that document. Leave blank for the system default (180 days)."
          value={warnUnreviewedAfterDays}
          onChange={setWarnUnreviewedAfterDays}
          disabled={isSaving}
        />
      </section>

      {/* Exclusion policy */}
      <section className="border-app-border bg-app-surface space-y-4 rounded-lg border p-5">
        <h2 className="text-app-ink text-sm font-semibold">
          Retrieval exclusion policy
        </h2>
        <Toggle
          id="auto-exclude-deprecated"
          label="Exclude deprecated sources from retrieval"
          description="When enabled, deprecated, archived, and superseded documents are removed from retrieved evidence. When all sources are excluded, the system falls back with a warning."
          value={autoExcludeDeprecated}
          onChange={setAutoExcludeDeprecated}
          disabled={isSaving}
        />
        <Toggle
          id="auto-exclude-expired"
          label="Exclude expired sources from retrieval"
          description="When enabled, documents past their expiry date are removed from retrieved evidence."
          value={autoExcludeExpired}
          onChange={setAutoExcludeExpired}
          disabled={isSaving}
        />
      </section>

      {saveError ? (
        <p
          role="alert"
          className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border px-4 py-2.5 text-sm"
        >
          {saveError}
        </p>
      ) : null}

      {saved ? (
        <p
          role="status"
          className="border-app-success bg-app-success-soft text-app-success rounded-lg border px-4 py-2.5 text-sm"
        >
          Freshness thresholds saved.
        </p>
      ) : null}

      <div className="flex items-center gap-3">
        <Button
          type="submit"
          disabled={!isDirty || isSaving}
          variant="primary"
          data-testid="save-freshness-thresholds"
        >
          {isSaving ? "Saving…" : "Save thresholds"}
        </Button>
        {initial.updated_at ? (
          <span className="text-app-ink-subtle text-[13px]">
            Last updated{" "}
            {new Date(initial.updated_at).toLocaleDateString(undefined, {
              year: "numeric",
              month: "short",
              day: "numeric",
            })}
          </span>
        ) : (
          <span className="text-app-ink-subtle text-[13px]">
            No overrides set — using defaults
          </span>
        )}
      </div>
    </form>
  );
}

export function AdminFreshnessThresholdPage() {
  const { data, isLoading, error } = useQuery({
    queryKey: QUERY_KEY,
    queryFn: getFreshnessThresholds,
    staleTime: 30_000,
  });

  if (isLoading) return <LoadingState />;
  if (isForbiddenError(error)) return <ForbiddenState />;
  if (error || !data) return <ErrorState error={error} />;

  return (
    <div className="mx-auto max-w-2xl space-y-6 py-8">
      <div>
        <h1 className="text-app-ink text-2xl font-semibold">
          Source Freshness Thresholds
        </h1>
        <p className="text-app-ink-muted mt-1 text-sm">
          Configure when answer trust panels show freshness warnings and which
          sources are excluded from retrieval by default. These settings apply
          to all answers in your organisation and override per-document
          thresholds where set.
        </p>
      </div>

      <div className="border-app-warning bg-app-warning-soft text-app-warning rounded-lg border px-4 py-3 text-sm">
        <strong>Note:</strong> Changes take effect immediately for new chat
        answers. Existing saved trust-metadata snapshots are not retroactively
        updated.
      </div>

      <PolicyForm initial={data} onSaved={() => {}} />
    </div>
  );
}
