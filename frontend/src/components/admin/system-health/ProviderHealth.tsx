"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import {
  FigureTable,
  type FigureColumn,
} from "@/components/admin/insights/FigureTable";
import type { DateWindow } from "@/components/admin/insights/period";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { SourceCountChips } from "@/components/admin/usage/CredentialBreakdown";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import {
  getProviderObservabilitySnapshot,
  type ProviderHealthCard,
} from "@/lib/api/provider-observability";
import { queryKeys } from "@/lib/api/query";

/** Shares from which a figure is marked. */
const LIMITS = { failure_rate: 0.05, timeout_rate: 0.02, fallback_rate: 0.1 };

/** How reliably and how fast each AI provider answers. */
export function ProviderHealth({
  title,
  window,
}: {
  title: string;
  window: DateWindow;
}) {
  const t = useTranslations("systemHealth.providers");
  const figures = useFigures();
  const [open, setOpen] = useState<ProviderHealthCard | null>(null);
  const providers = useQuery({
    queryKey: queryKeys.admin.providerObservability(window),
    queryFn: () => getProviderObservabilitySnapshot(window),
  });
  const { data } = providers;
  const rate = (
    id: keyof typeof LIMITS,
    wideOnly?: boolean,
  ): FigureColumn<ProviderHealthCard> => ({
    id,
    header: t(id),
    align: "end",
    wideOnly,
    cell: (row) => {
      const value = row[id];
      if (value === null) return "-";
      const high = value > LIMITS[id];
      return (
        <span className={clsx(high && "text-app-danger font-medium")}>
          {figures.finePercent(value)}
        </span>
      );
    },
  });
  return (
    <>
      <Section title={title} description={t("hint")}>
        <SectionState
          isLoading={providers.isPending}
          error={providers.error}
          onRetry={() => void providers.refetch()}
          isEmpty={data?.providers.length === 0}
          emptyTitle={t("empty")}
          emptyDescription={t("emptyHint")}
        >
          {data ? (
            <FigureTable
              label={title}
              columns={[
                {
                  id: "provider",
                  header: t("provider"),
                  cell: (row) => row.provider_key,
                },
                {
                  id: "calls",
                  header: t("calls"),
                  align: "end",
                  cell: (row) => figures.number(row.total_events),
                },
                rate("failure_rate"),
                rate("timeout_rate", true),
                rate("fallback_rate", true),
                {
                  id: "slow",
                  header: t("p95_latency_ms"),
                  align: "end",
                  cell: (row) =>
                    row.p95_latency_ms === null
                      ? "-"
                      : figures.seconds(row.p95_latency_ms),
                },
              ]}
              rows={data.providers}
              rowId={(row) => row.provider_key}
              onRowOpen={setOpen}
            />
          ) : null}
        </SectionState>
      </Section>
      <SourceCountChips breakdown={data?.credential_source_breakdown} />
      {open ? (
        <ProviderDrawer card={open} onClose={() => setOpen(null)} />
      ) : null}
    </>
  );
}

/** All figures of one provider and what the backend suggests to watch. */
function ProviderDrawer({
  card,
  onClose,
}: {
  card: ProviderHealthCard;
  onClose: () => void;
}) {
  const t = useTranslations("systemHealth.providers");
  const figures = useFigures();
  const counted = (key: string, count: number, share: number | null) => ({
    label: t(key),
    value:
      share === null
        ? figures.number(count)
        : `${figures.number(count)} (${figures.finePercent(share)})`,
  });
  const time = (key: string, value: number | null) => ({
    label: t(key),
    value: value === null ? null : figures.seconds(value),
  });
  const amount = (value: number, unit: string) =>
    unit === "ms" ? figures.seconds(value) : figures.finePercent(value);
  return (
    <Drawer open onClose={onClose} title={card.provider_key}>
      <div className="space-y-6">
        <FactList
          inDrawer
          facts={[
            { label: t("calls"), value: figures.number(card.total_events) },
            counted("failure_rate", card.failed_events, card.failure_rate),
            counted("timeout_rate", card.timed_out_events, card.timeout_rate),
            counted("fallback_rate", card.fallback_events, card.fallback_rate),
            counted("retry_rate", card.retry_events, card.retry_rate),
            {
              label: t("retries"),
              value: card.avg_retry_count?.toFixed(2) ?? null,
            },
            time("avg_latency_ms", card.avg_latency_ms),
            time("p95_latency_ms", card.p95_latency_ms),
          ]}
        />
        {card.slo_suggestions.length > 0 ? (
          <Section title={t("watch")}>
            <ul className="space-y-4">
              {card.slo_suggestions.map((tip) => (
                <li key={tip.metric} className="text-sm">
                  <p className="text-app-ink font-medium">
                    {t("tip", {
                      metric: t.has(tip.metric) ? t(tip.metric) : tip.metric,
                      value: amount(tip.current_value, tip.unit),
                      limit: amount(tip.suggested_threshold, tip.unit),
                    })}
                  </p>
                  <p className="text-app-ink-muted mt-1">{tip.rationale}</p>
                </li>
              ))}
            </ul>
          </Section>
        ) : null}
      </div>
    </Drawer>
  );
}
