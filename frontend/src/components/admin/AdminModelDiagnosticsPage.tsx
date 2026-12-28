"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { wordFor } from "@/components/admin/kit/words";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import type { TableColumn } from "@/components/ui/table/types";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  getModelProviderDiagnostics,
  testModelProviderConnection,
  type CapabilitySummary,
  type ProviderCard,
} from "@/lib/api/model-provider-diagnostics";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

type TestKey = "chat" | "embeddings";
type TestOutcome = {
  status: string;
  latency: number | null | undefined;
  message: string | null | undefined;
};
const STATUSES = [
  "ok",
  "configuration_error",
  "unknown_provider",
  "unreachable",
  "timeout",
  "error",
];
const TASKS = [
  "chat",
  "summarization",
  "comparison",
  "embeddings",
  "evaluations",
  "agentic",
  "utility",
  "rerank",
];
const providerKey = (card: ProviderCard) => card.provider_key;

/** Can the models be reached, and what can they do. */
export function AdminModelDiagnosticsPage() {
  const { state } = useAuthSession();
  if (state.status !== "authenticated") return <ForbiddenState />;
  return <Connections canTest={canViewAdminUsage(state.session?.role)} />;
}

function Connections({ canTest }: { canTest: boolean }) {
  const t = useTranslations("adminModelDiagnostics");
  const tTask = useTranslations("adminModelProfiles.tasks");
  const [outcomes, setOutcomes] = useState<Record<string, TestOutcome>>({});

  const query = useQuery({
    queryKey: queryKeys.modelProviderDiagnostics.providers,
    queryFn: getModelProviderDiagnostics,
  });
  const testMutation = useMutation({
    mutationFn: (key: TestKey) =>
      testModelProviderConnection({ provider_key: key }),
    onSuccess: (result, key) =>
      setOutcomes((current) => ({
        ...current,
        [key]: {
          status: result.status,
          latency: result.latency_ms,
          message: result.error_message,
        },
      })),
    onError: (error, key) =>
      setOutcomes((current) => ({
        ...current,
        [key]: {
          status: "error",
          latency: null,
          message: getApiErrorMessage(error),
        },
      })),
  });
  const testing = testMutation.isPending ? testMutation.variables : null;

  const columns = useMemo<TableColumn<ProviderCard>[]>(() => {
    const abilities = (can: CapabilitySummary) =>
      [
        can.supports_streaming && t("capabilities.streaming"),
        can.supports_json_mode && t("capabilities.jsonMode"),
        can.supports_tool_calling && t("capabilities.toolCalling"),
        can.is_embedding_model && t("capabilities.embedding"),
        can.embedding_dimension != null &&
          t("dimension", { count: can.embedding_dimension }),
        can.context_window != null &&
          t("contextWindow", { count: Math.round(can.context_window / 1000) }),
      ]
        .filter(Boolean)
        .join(", ");
    return [
      {
        id: "use",
        header: t("columns.use"),
        cell: (card) =>
          wordFor(["chat", "embeddings"], card.provider_key, (key) =>
            t(key === "chat" ? "generation" : "embeddings"),
          ),
      },
      {
        id: "model",
        header: t("columns.model"),
        cell: (card) => (
          <>
            <bdi dir="ltr" className="block break-words">
              {card.model_name || "-"}
            </bdi>
            <span className="text-app-ink-subtle text-[13px]">
              {card.provider_type}
            </span>
          </>
        ),
      },
      {
        id: "key",
        header: t("columns.state"),
        cell: (card) =>
          card.is_configured ? (
            t("configured")
          ) : (
            <StateText tone="danger" label={t("notConfigured")} />
          ),
      },
      {
        id: "can",
        header: t("columns.can"),
        cell: (card) => (card.capability && abilities(card.capability)) || "-",
      },
      {
        id: "tasks",
        header: t("columns.tasks"),
        cell: (card) =>
          card.task_assignments
            .map((task) => wordFor(TASKS, task, (key) => tTask(key)))
            .join(", "),
        defaultHidden: true,
      },
      {
        id: "test",
        header: t("columns.test"),
        cell: (card) => {
          if (testing === card.provider_key) return t("testing");
          const outcome = outcomes[card.provider_key];
          if (!outcome) return t("notTested");
          return (
            <span role="status">
              <StateText
                tone={outcome.status === "ok" ? "neutral" : "danger"}
                label={wordFor(STATUSES, outcome.status, (key) =>
                  t(`statuses.${key}`),
                )}
              />
              {outcome.latency != null ? (
                <span className="text-app-ink-subtle">
                  {" "}
                  {outcome.latency} ms
                </span>
              ) : null}
              {outcome.message ? (
                <span className="text-app-ink-muted block break-words">
                  {outcome.message}
                </span>
              ) : null}
            </span>
          );
        },
      },
    ];
  }, [outcomes, t, tTask, testing]);

  const cards = query.data?.providers ?? [];
  return (
    <TabPage description={t("explain")}>
      {cards.some((card) => !card.is_configured) ? (
        <Notice tone="warning">{t("credentialsWarning")}</Notice>
      ) : null}
      {cards.some((card) => card.reindex_required) ? (
        <Notice tone="warning">{t("reindexWarning")}</Notice>
      ) : null}
      <AdminTable
        label={t("label")}
        columns={columns}
        rows={cards}
        rowId={providerKey}
        rowLabel={(card) => card.model_name || card.provider_key}
        rowActions={(card) =>
          canTest
            ? [
                {
                  label: t("testConnection"),
                  disabled: testing !== null,
                  onSelect: () =>
                    testMutation.mutate(card.provider_key as TestKey),
                },
              ]
            : []
        }
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("empty")}
      />
    </TabPage>
  );
}
