"use client";

import { Button } from "@/components/ui/Button";
import { useState } from "react";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  getModelProviderDiagnostics,
  testModelProviderConnection,
  type CapabilitySummary,
  type ProviderCard,
  type ProviderTestStatus,
  type TestProviderResponse,
} from "@/lib/api/model-provider-diagnostics";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";

const STATUS_COLORS: Record<ProviderTestStatus, string> = {
  ok: "bg-app-success-soft text-app-success",
  configuration_error: "bg-app-warning-soft text-app-warning",
  unknown_provider: "bg-app-danger-soft text-app-danger",
  unreachable: "bg-app-danger-soft text-app-danger",
  timeout: "bg-app-warning-soft text-app-warning",
  error: "bg-app-danger-soft text-app-danger",
};

function CapabilityBadges({ cap }: { cap: CapabilitySummary }) {
  const t = useTranslations("adminModelDiagnostics");
  const badges: { label: string; active: boolean }[] = [
    { label: t("capabilities.jsonMode"), active: cap.supports_json_mode },
    { label: t("capabilities.toolCalling"), active: cap.supports_tool_calling },
    { label: t("capabilities.streaming"), active: cap.supports_streaming },
    { label: t("capabilities.embedding"), active: cap.is_embedding_model },
  ];

  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {badges.map(({ label, active }) => (
        <span
          key={label}
          className={`inline-flex items-center rounded px-2 py-0.5 text-xs font-medium ${
            active
              ? "bg-app-accent-soft text-app-accent"
              : "bg-app-muted text-app-ink-subtle line-through"
          }`}
        >
          {label}
        </span>
      ))}
      {cap.embedding_dimension != null && (
        <span className="bg-app-accent-soft text-app-accent inline-flex items-center rounded px-2 py-0.5 text-[13px] font-medium">
          {cap.embedding_dimension}d
        </span>
      )}
      {cap.context_window != null && (
        <span className="bg-app-accent-soft text-app-accent inline-flex items-center rounded px-2 py-0.5 text-[13px] font-medium">
          {t("contextWindow", {
            count: (cap.context_window / 1000).toFixed(0),
          })}
        </span>
      )}
    </div>
  );
}

type TestResultPanelProps = {
  result: TestProviderResponse;
};

function TestResultPanel({ result }: TestResultPanelProps) {
  const t = useTranslations("adminModelDiagnostics");
  const statusClass =
    STATUS_COLORS[result.status] ?? "bg-app-muted text-app-ink";
  const statusLabel = t(`statuses.${result.status}`);

  return (
    <div className="border-app-border bg-app-subtle mt-3 rounded-lg border p-3">
      <div className="flex items-center gap-2">
        <span
          className={`rounded px-2 py-0.5 text-xs font-bold ${statusClass}`}
        >
          {statusLabel}
        </span>
        {result.latency_ms != null && (
          <span className="text-app-ink-subtle text-[13px]">
            {result.latency_ms} ms
          </span>
        )}
      </div>
      {result.error_message && (
        <p className="text-app-danger mt-1.5 text-[13px]">
          {result.error_message}
        </p>
      )}
    </div>
  );
}

type ProviderCardProps = {
  card: ProviderCard;
  isAdmin: boolean;
  testResult: TestProviderResponse | null;
  isTesting: boolean;
  onTest: (providerKey: "chat" | "embeddings") => void;
};

function ProviderCardPanel({
  card,
  isAdmin,
  testResult,
  isTesting,
  onTest,
}: ProviderCardProps) {
  const t = useTranslations("adminModelDiagnostics");
  const title =
    card.provider_key === "chat"
      ? t("generation")
      : card.provider_key === "embeddings"
        ? t("embeddings")
        : card.provider_key;

  return (
    <div className="border-app-border bg-app-surface rounded-lg border p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-app-ink-muted text-[13px] font-semibold">
            {t("providerHeading", { name: title })}
          </p>
          <h2 className="text-app-ink mt-0.5 text-lg font-semibold">
            {card.model_name || "—"}
          </h2>
          <p className="text-app-ink-muted text-sm">{card.provider_type}</p>
        </div>
        <span
          className={`mt-0.5 rounded-full px-3 py-1 text-xs font-bold ${
            card.is_configured
              ? "bg-app-success-soft text-app-success"
              : "bg-app-warning-soft text-app-warning"
          }`}
        >
          {card.is_configured ? t("configured") : t("notConfigured")}
        </span>
      </div>

      <div className="mt-3">
        <p className="text-app-ink-muted text-[13px] font-semibold">
          {t("taskAssignments")}
        </p>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {card.task_assignments.map((task) => (
            <span
              key={task}
              className="bg-app-muted text-app-ink rounded px-2 py-0.5 text-[13px] font-medium"
            >
              {task}
            </span>
          ))}
        </div>
      </div>

      {card.capability != null && (
        <div className="mt-3">
          <p className="text-app-ink-muted text-[13px] font-semibold">
            {t("capabilitiesTitle")}
          </p>
          <CapabilityBadges cap={card.capability} />
        </div>
      )}

      {card.reindex_required && (
        <div className="border-app-warning bg-app-warning-soft text-app-warning mt-3 rounded-lg border px-3 py-2 text-[13px]">
          {t("reindexWarning")}
        </div>
      )}

      {!card.is_configured && (
        <div className="border-app-warning bg-app-warning-soft text-app-warning mt-3 rounded-lg border px-3 py-2 text-[13px]">
          {t("credentialsWarning")}
        </div>
      )}

      {isAdmin && (
        <div className="mt-4">
          <Button
            onClick={() => onTest(card.provider_key as "chat" | "embeddings")}
            disabled={isTesting}
          >
            {isTesting ? t("testing") : t("testConnection")}
          </Button>
          {testResult != null && <TestResultPanel result={testResult} />}
        </div>
      )}
    </div>
  );
}

export function AdminModelDiagnosticsPage() {
  const t = useTranslations("adminModelDiagnostics");
  const { state } = useAuthSession();
  const role = state.session?.role;
  const isAuthenticated = state.status === "authenticated";
  const isAdmin = canViewAdminUsage(role);

  const [testResults, setTestResults] = useState<
    Partial<Record<string, TestProviderResponse>>
  >({});
  const [testingKey, setTestingKey] = useState<string | null>(null);

  const diagnosticsQuery = useQuery({
    queryKey: queryKeys.modelProviderDiagnostics.providers,
    queryFn: () => getModelProviderDiagnostics(),
    enabled: isAuthenticated,
  });

  const testMutation = useMutation({
    mutationFn: (providerKey: "chat" | "embeddings") =>
      testModelProviderConnection({ provider_key: providerKey }),
  });

  async function handleTest(providerKey: "chat" | "embeddings") {
    setTestingKey(providerKey);
    try {
      const result = await testMutation.mutateAsync(providerKey);
      setTestResults((prev) => ({ ...prev, [providerKey]: result }));
    } catch (err) {
      setTestResults((prev) => ({
        ...prev,
        [providerKey]: {
          provider_key: providerKey,
          provider_type: "",
          model_name: "",
          status: "error",
          latency_ms: null,
          error_code: "error",
          error_message: getApiErrorMessage(err),
        },
      }));
    } finally {
      setTestingKey(null);
    }
  }

  if (!isAuthenticated) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <ForbiddenState
          title={t("restricted")}
          description={t("restrictedDescription")}
          compact={false}
        />
      </section>
    );
  }

  const forbiddenError =
    diagnosticsQuery.isError &&
    isForbiddenError(diagnosticsQuery.error) &&
    diagnosticsQuery.error;

  if (forbiddenError) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <ForbiddenState
          title={t("unavailable")}
          description={t("unavailableDescription")}
          requestId={extractRequestIdFromError(forbiddenError)}
        />
      </section>
    );
  }

  if (diagnosticsQuery.isLoading) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <LoadingState
          title={t("loading")}
          description={t("loadingDescription")}
          compact={false}
        />
      </section>
    );
  }

  if (diagnosticsQuery.isError) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <ErrorState
          title={t("loadError")}
          description={getApiErrorMessage(diagnosticsQuery.error)}
          compact={false}
          requestId={extractRequestIdFromError(diagnosticsQuery.error)}
          onRetry={() => diagnosticsQuery.refetch()}
        />
      </section>
    );
  }

  const providers = diagnosticsQuery.data?.providers ?? [];

  return (
    <section className="space-y-6 px-4 py-5 lg:px-8 lg:py-8">
      <header className="border-app-border bg-app-surface rounded-lg border p-5">
        <p className="text-app-ink-muted mb-1 text-[13px] font-semibold">
          {t("eyebrow")}
        </p>
        <h1 className="text-app-ink mb-2 text-2xl font-semibold lg:text-3xl">
          {t("title")}
        </h1>
        <p className="text-app-ink-muted max-w-3xl text-sm">
          {t("description")}
          {isAdmin ? ` ${t("adminDescription")}` : ""}
        </p>
      </header>

      {providers.length === 0 ? (
        <div className="border-app-border bg-app-surface rounded-lg border p-8 text-center">
          <p className="text-app-ink-muted text-sm">{t("empty")}</p>
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-2">
          {providers.map((card) => (
            <ProviderCardPanel
              key={card.provider_key}
              card={card}
              isAdmin={isAdmin}
              testResult={testResults[card.provider_key] ?? null}
              isTesting={testingKey === card.provider_key}
              onTest={handleTest}
            />
          ))}
        </div>
      )}
    </section>
  );
}
