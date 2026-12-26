"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import {
  Card,
  MutationError,
  QueryView,
  SECONDARY_BUTTON,
} from "@/components/protect/ui";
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
      <button
        type="button"
        className={SECONDARY_BUTTON}
        disabled={start.isPending}
        onClick={() => start.mutate(key)}
      >
        {t("rescan")}
      </button>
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
    <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      {tiles.map(([key, value, note]) => (
        <div key={key} className="bg-app-subtle rounded-xl p-4">
          <dt className="text-app-ink-muted text-sm">{t(key)}</dt>
          <dd className="text-2xl font-bold">
            {format.number(value)}{" "}
            <span className="text-app-ink-muted text-sm font-normal">
              {note}
            </span>
          </dd>
        </div>
      ))}
    </dl>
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
  return (
    <QueryView query={query}>
      {(data) => (
        <div className="space-y-6">
          <Card
            title={t("title")}
            description={
              data.last_full_scan_at
                ? t("lastScan", {
                    date: format.dateTime(new Date(data.last_full_scan_at), {
                      dateStyle: "medium",
                      timeStyle: "short",
                    }),
                  })
                : t("neverScanned")
            }
            action={
              <RescanControl
                active={data.active_rescan}
                canManage={hasPermission("ai_security:manage")}
              />
            }
          >
            <Numbers data={data} />
          </Card>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card
              title={t("byDetector")}
              action={
                <Link
                  href="/protect/findings"
                  className="text-app-accent text-sm font-semibold underline"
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
            </Card>
            <Card title={t("byCollection")}>
              <Ranking
                rows={data.by_collection.map((row) => ({
                  id: row.collection_id,
                  name: row.name,
                  value: row.documents,
                }))}
              />
            </Card>
          </div>
        </div>
      )}
    </QueryView>
  );
}
