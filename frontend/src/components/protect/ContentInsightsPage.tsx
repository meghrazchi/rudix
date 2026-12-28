"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import { Section } from "@/components/admin/insights/Section";
import { MutationError, QueryView } from "@/components/protect/parts";
import { ProtectPage } from "@/components/protect/ProtectShell";
import { Button, StatTile } from "@/components/ui";
import { EmptyState } from "@/components/states/EmptyState";
import { getScanInsights, startRescan } from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";
import type { Rescan, ScanInsights } from "@/lib/schemas/content-protection";
import { useEffectivePermissions } from "@/lib/use-permissions";

const RESCAN_POLL_MS = 5000;

function RescanControl({
  active,
  canManage,
}: {
  active: Rescan | null;
  canManage: boolean;
}) {
  const t = useTranslations("protect.content");
  const queryClient = useQueryClient();
  // One key per attempt: a click that is repeated after a timeout finds the same run.
  const [key, setKey] = useState(() => crypto.randomUUID());
  const start = useMutation({
    mutationFn: (attempt: string) => startRescan(attempt),
    onSuccess: () => {
      setKey(crypto.randomUUID());
      return queryClient.invalidateQueries({
        queryKey: protectKeys.scanInsights,
      });
    },
  });
  if (active) {
    return (
      <p role="status" className="text-sm">
        {t("rescanProgress", {
          // Documents that failed are among those that were worked on.
          done: active.documents_scanned,
          total: active.documents_total,
        })}
      </p>
    );
  }
  if (!canManage) return null;
  return (
    <div className="space-y-1">
      <Button loading={start.isPending} onClick={() => start.mutate(key)}>
        {t("rescan")}
      </Button>
      <MutationError error={start.error} />
    </div>
  );
}

function Numbers({ data }: { data: ScanInsights }) {
  const t = useTranslations("protect.content");
  const format = useFormatter();
  const ofAll = t("ofDocuments", { total: data.documents_total });
  const tiles: [string, number, string][] = [
    ["scanned", data.documents_scanned, ofAll],
    ["restricted", data.documents_restricted, ofAll],
    ["overShared", data.documents_over_shared, ofAll],
  ];
  if (data.documents_failed !== null) {
    tiles.push(["notScanned", data.documents_failed, t("inLastScan")]);
  }
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      {tiles.map(([key, value, note]) => (
        <StatTile
          key={key}
          label={t(key)}
          value={format.number(value)}
          note={note}
        />
      ))}
    </div>
  );
}

/** Name, amount, and a bar that compares the rows with the largest one. */
function Ranking({
  rows,
}: {
  rows: { id: string; name: string; value: number; note?: string }[];
}) {
  const t = useTranslations("protect.content");
  const format = useFormatter();
  if (rows.length === 0) return <EmptyState compact title={t("noFindings")} />;
  const largest = Math.max(1, ...rows.map((row) => row.value));
  return (
    <ul className="space-y-3 text-sm">
      {rows.map((row) => (
        <li key={row.id}>
          <div className="flex justify-between gap-4">
            <span className="min-w-0 break-words">{row.name}</span>
            <span className="tabular-nums">{format.number(row.value)}</span>
          </div>
          <div aria-hidden="true" className="bg-app-muted mt-1 h-2 rounded">
            <div
              className="h-2 rounded bg-[var(--app-threat-1)]"
              style={{ width: `${(row.value / largest) * 100}%` }}
            />
          </div>
          {row.note ? (
            <p className="text-app-ink-muted text-xs">{row.note}</p>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function ContentInsightsPage() {
  const t = useTranslations("protect.content");
  const format = useFormatter();
  const { hasPermission } = useEffectivePermissions();
  const query = useQuery({
    queryKey: protectKeys.scanInsights,
    queryFn: getScanInsights,
    refetchInterval: ({ state }) =>
      state.data?.active_rescan ? RESCAN_POLL_MS : false,
  });
  const lastScan = query.data?.last_full_scan_at;
  return (
    <ProtectPage
      page="contentInsights"
      title={t("pageTitle")}
      description={t("description")}
      actions={
        query.data ? (
          <RescanControl
            active={query.data.active_rescan}
            canManage={hasPermission("ai_security:manage")}
          />
        ) : null
      }
    >
      <QueryView query={query}>
        {(data) => (
          <>
            <Section
              title={t("title")}
              description={
                lastScan
                  ? t("lastScan", {
                      date: format.dateTime(new Date(lastScan), {
                        dateStyle: "medium",
                        timeStyle: "short",
                      }),
                    })
                  : t("neverScanned")
              }
            >
              <Numbers data={data} />
            </Section>
            <div className="grid gap-8 lg:grid-cols-2">
              <Section
                title={t("byDetector")}
                actions={
                  <Link
                    href="/protect/findings"
                    className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
                  >
                    {t("openFindings")}
                  </Link>
                }
              >
                <Ranking
                  rows={data.by_detector.map((row) => ({
                    id: row.detector_id,
                    name: row.name,
                    value: row.findings,
                    note: t("overSharedCount", { count: row.over_shared }),
                  }))}
                />
              </Section>
              <Section title={t("byCollection")}>
                <Ranking
                  rows={data.by_collection.map((row) => ({
                    id: row.collection_id,
                    name: row.name,
                    value: row.documents,
                  }))}
                />
              </Section>
            </div>
          </>
        )}
      </QueryView>
    </ProtectPage>
  );
}
