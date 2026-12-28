"use client";

import { useTranslations } from "next-intl";

import { StatusText } from "@/components/documents/StatusText";
import type { DocumentProfile, ExtractionSnapshot } from "@/lib/api/documents";

type DocumentExtractionDiagnosticsPanelProps = {
  snapshot: ExtractionSnapshot;
};

/** Files that cannot be read are the only profiles worth a mark. */
const PROBLEM_PROFILES: DocumentProfile[] = ["encrypted", "corrupted"];

function MetricRow({
  label,
  value,
}: {
  label: string;
  value: React.ReactNode;
}) {
  return (
    <div className="border-app-border flex items-center justify-between border-b py-1.5 last:border-0">
      <span className="text-app-ink-subtle text-sm">{label}</span>
      <span className="text-app-ink text-sm font-medium">{value}</span>
    </div>
  );
}

function ConfidenceBar({ value }: { value: number }) {
  const pct = Math.round(value * 100);
  const color =
    pct >= 80
      ? "bg-app-success"
      : pct >= 50
        ? "bg-app-warning"
        : "bg-app-danger";
  return (
    <div className="flex items-center gap-2">
      <div className="bg-app-muted h-2 w-24 overflow-hidden rounded-full">
        <div
          className={`h-full rounded-full ${color}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="text-app-ink text-sm font-medium">{pct}%</span>
    </div>
  );
}

export function DocumentExtractionDiagnosticsPanel({
  snapshot,
}: DocumentExtractionDiagnosticsPanelProps) {
  const t = useTranslations("documents.extractionDiagnostics");
  const profileLabels: Record<DocumentProfile, string> = {
    text_based: t("profiles.text_based"),
    scanned: t("profiles.scanned"),
    mixed: t("profiles.mixed"),
    table_heavy: t("profiles.table_heavy"),
    figure_heavy: t("profiles.figure_heavy"),
    form_like: t("profiles.form_like"),
    encrypted: t("profiles.encrypted"),
    corrupted: t("profiles.corrupted"),
    unsupported: t("profiles.unsupported"),
  };
  const profile = snapshot.document_profile;
  const profileLabel = profileLabels[profile] ?? profile;

  const pagesWithOcr = snapshot.pages.filter((p) => p.requires_ocr).length;
  const pagesWithTables = snapshot.pages.filter(
    (p) => p.table_block_count > 0,
  ).length;
  const pagesWithImages = snapshot.pages.filter(
    (p) => p.image_block_count > 0,
  ).length;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <StatusText
          label={profileLabel}
          tone={PROBLEM_PROFILES.includes(profile) ? "danger" : "neutral"}
        />
        {snapshot.is_encrypted ? (
          <StatusText label={t("encryptedBadge")} tone="danger" />
        ) : null}
      </div>

      <div className="divide-app-border border-app-border bg-app-surface divide-y rounded-lg border">
        <div className="px-4 py-3">
          <MetricRow label={t("pages")} value={snapshot.page_count} />
          <MetricRow
            label={t("textBlocks")}
            value={snapshot.total_text_blocks}
          />
          <MetricRow
            label={t("tablesFound")}
            value={snapshot.total_table_blocks}
          />
          <MetricRow
            label={t("imagesFigures")}
            value={snapshot.total_image_blocks}
          />
          <MetricRow
            label={t("pagesRequiringOcr")}
            value={pagesWithOcr > 0 ? pagesWithOcr : t("none")}
          />
          <MetricRow
            label={t("pagesWithTables")}
            value={pagesWithTables > 0 ? pagesWithTables : t("none")}
          />
          <MetricRow
            label={t("pagesWithImages")}
            value={pagesWithImages > 0 ? pagesWithImages : t("none")}
          />
          <MetricRow
            label={t("extractionEngine")}
            value={snapshot.extraction_engine}
          />
          <MetricRow
            label={t("extractionConfidence")}
            value={<ConfidenceBar value={snapshot.extraction_confidence} />}
          />
          <MetricRow
            label={t("duration")}
            value={`${snapshot.duration_ms} ms`}
          />
        </div>
      </div>

      {snapshot.warnings.length > 0 && (
        <div className="border-app-warning/25 bg-app-warning-soft rounded-lg border p-3">
          <p className="text-app-warning mb-1 text-xs font-semibold">
            {t("warningsTitle", { count: snapshot.warnings.length })}
          </p>
          <ul className="space-y-1">
            {snapshot.warnings.slice(0, 5).map((w, i) => (
              <li key={i} className="text-app-warning text-xs leading-snug">
                {w}
              </li>
            ))}
            {snapshot.warnings.length > 5 && (
              <li className="text-app-warning text-xs italic">
                {t("moreWarnings", { count: snapshot.warnings.length - 5 })}
              </li>
            )}
          </ul>
        </div>
      )}

      {snapshot.pages.length > 0 && (
        <div>
          <p className="text-app-ink-subtle mb-2 text-xs font-semibold">
            {t("pageBreakdown")}
          </p>
          <div className="max-h-48 space-y-1 overflow-y-auto pe-1">
            {snapshot.pages.map((page) => (
              <div
                key={page.page_number}
                className="bg-app-subtle text-app-ink-muted flex items-center gap-2 rounded px-2 py-1 text-xs"
              >
                <span className="w-14 shrink-0 font-medium">
                  {t("pageLabel", { n: page.page_number })}
                </span>
                <span className="text-app-ink-subtle w-20">
                  {t("charCount", { n: page.char_count.toLocaleString() })}
                </span>
                {page.table_block_count > 0 && (
                  <span className="text-app-ink-muted">
                    {page.table_block_count}T
                  </span>
                )}
                {page.image_block_count > 0 && (
                  <span className="text-app-accent">
                    {page.image_block_count}I
                  </span>
                )}
                {page.requires_ocr && (
                  <span className="text-app-warning font-medium">OCR</span>
                )}
                {page.warnings.length > 0 && (
                  <span className="text-app-danger" title={page.warnings[0]}>
                    ⚠
                  </span>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
