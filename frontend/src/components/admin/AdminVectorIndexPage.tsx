"use client";

import { useQuery } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { FactList, type Fact } from "@/components/admin/insights/FactList";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import type { SupportedLocale } from "@/i18n/routing";
import { queryKeys } from "@/lib/api/query";
import {
  getVectorIndexStatus,
  progressFraction,
  type VectorIndexStatus,
} from "@/lib/api/vector-index";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { formatDateTime } from "@/lib/i18n-format";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { useAuthSession } from "@/lib/use-auth-session";

// Poll only while a generation is building or verifying (R06-08).
export const VECTOR_INDEX_POLL_MS = 15_000;

export function vectorIndexRefetchInterval(
  data: VectorIndexStatus | undefined,
): number | false {
  return data?.building ? VECTOR_INDEX_POLL_MS : false;
}

function ActiveIndex({ status }: { status: VectorIndexStatus }) {
  const t = useTranslations("adminVectorIndex");
  const locale = useLocale() as SupportedLocale;
  const { number } = useFigures();
  const active = status.active;
  const facts: Fact[] = active
    ? [
        { label: t("active.model"), value: active.embedding_model },
        { label: t("active.dimensions"), value: number(active.vector_size) },
        {
          label: t("active.generation"),
          value:
            active.generation === null
              ? t("active.legacyGeneration")
              : number(active.generation),
        },
      ]
    : [];
  if (active?.activated_at) {
    facts.push({
      label: t("active.activatedAt"),
      value: formatDateTime(active.activated_at, locale),
    });
  }
  return (
    <Section
      title={t("active.title")}
      description={status.legacy_mode ? t("legacyNotice") : undefined}
    >
      {active ? (
        <FactList facts={facts} />
      ) : (
        <p className="text-app-ink-muted text-sm">
          <span className="text-app-ink block font-medium">
            {t("active.notAdoptedTitle")}
          </span>
          {t("active.notAdoptedDescription")}
        </p>
      )}
    </Section>
  );
}

function Rebuild({ status }: { status: VectorIndexStatus }) {
  const t = useTranslations("adminVectorIndex.building");
  const locale = useLocale() as SupportedLocale;
  const { number, percent } = useFigures();
  const building = status.building;
  if (!building) {
    return (
      <Section title={t("title")}>
        <p className="text-app-ink-muted text-sm">{t("noneTitle")}</p>
      </Section>
    );
  }
  const share = progressFraction(status.progress);
  return (
    <Section title={t("title")} description={t("servingNote")}>
      <div className="mb-6 max-w-xl text-sm">
        <div className="mb-2 flex flex-wrap justify-between gap-x-4">
          <span className="text-app-ink font-medium">{t("progressLabel")}</span>
          <span className="text-app-ink-muted tabular-nums">
            {t("progressValue", {
              done: number(status.progress?.documents_done ?? 0),
              total: number(status.progress?.documents_total ?? 0),
              percent: percent(share),
            })}
          </span>
        </div>
        <div
          role="progressbar"
          aria-label={t("progressLabel")}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(share * 100)}
          className="bg-app-muted h-1.5 overflow-hidden rounded-full"
        >
          <div
            className="bg-app-accent h-full rounded-full"
            style={{ width: `${share * 100}%` }}
          />
        </div>
      </div>
      <FactList
        facts={[
          { label: t("model"), value: building.embedding_model },
          { label: t("state"), value: t(`states.${building.state}`) },
          {
            label: t("startedAt"),
            value: formatDateTime(building.started_at, locale),
          },
        ]}
      />
    </Section>
  );
}

/** Which search index answers questions, and how far a rebuild is. */
export function AdminVectorIndexPage() {
  const tNav = useTranslations("nav.items.searchIndex");
  const { state } = useAuthSession();
  const allowed = canViewAdminUsage(state.session?.role);
  const interval = useRealtimeAwareInterval(
    (query: { state: { data?: VectorIndexStatus } }) =>
      vectorIndexRefetchInterval(query.state.data),
    { covered: false },
  );
  const query = useQuery({
    queryKey: queryKeys.admin.vectorIndexStatus,
    queryFn: getVectorIndexStatus,
    enabled: allowed,
    refetchInterval: interval,
    refetchIntervalInBackground: false,
  });

  if (!allowed || isForbiddenError(query.error)) {
    return (
      <PageContainer>
        <ForbiddenState requestId={extractRequestIdFromError(query.error)} />
      </PageContainer>
    );
  }
  return (
    <PageContainer>
      <PageHeader title={tNav("label")} description={tNav("description")} />
      <SectionState
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {query.data ? (
          <div className="space-y-10">
            <ActiveIndex status={query.data} />
            <Rebuild status={query.data} />
          </div>
        ) : null}
      </SectionState>
    </PageContainer>
  );
}
