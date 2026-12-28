"use client";

import { useTranslations } from "next-intl";

import { FigureTable } from "@/components/admin/insights/FigureTable";
import type { HealthDependency } from "@/lib/api/health";

type Part = HealthDependency & { name: string };

const SENSITIVE = /(token|secret|key|password|credential|authorization|api)/i;
const MAX_FACTS = 6;
const MAX_LENGTH = 120;

/** Settings the backend reports about a part, without anything secret. */
export function safeFacts(
  metadata: HealthDependency["metadata"],
): { key: string; value: string | null }[] {
  return Object.entries(metadata ?? {})
    .filter(([, value]) => value !== null && value !== "")
    .slice(0, MAX_FACTS)
    .map(([key, value]) => {
      if (SENSITIVE.test(key) || typeof value === "object") {
        return { key, value: null };
      }
      const text = String(value);
      return {
        key,
        value:
          text.length > MAX_LENGTH ? `${text.slice(0, MAX_LENGTH)}...` : text,
      };
    });
}

/** Every part the API depends on, the failing ones first. */
export function ComponentTable({
  parts,
}: {
  parts: Record<string, HealthDependency>;
}) {
  const t = useTranslations("systemHealth.components");
  const rows: Part[] = Object.entries(parts)
    .map(([name, part]) => ({ ...part, name }))
    .sort((left, right) => Number(left.ok) - Number(right.ok));
  const reason = (part: Part) =>
    part.detail && t.has(`reasons.${part.detail}`)
      ? t(`reasons.${part.detail}`)
      : t("noAnswer");
  return (
    <FigureTable
      label={t("title")}
      columns={[
        {
          id: "part",
          header: t("part"),
          cell: (row) => (
            <>
              {t.has(`names.${row.name}`) ? t(`names.${row.name}`) : row.name}
              {t.has(`purposes.${row.name}`) ? (
                <span className="text-app-ink-muted block font-normal">
                  {t(`purposes.${row.name}`)}
                </span>
              ) : null}
            </>
          ),
        },
        {
          id: "status",
          header: t("status"),
          cell: (row) =>
            row.ok ? (
              t("works")
            ) : (
              <span className="text-app-danger font-medium">{reason(row)}</span>
            ),
        },
        {
          id: "details",
          header: t("details"),
          wideOnly: true,
          cell: (row) => (
            <ul dir="ltr" className="text-app-ink-muted break-all rtl:text-end">
              {safeFacts(row.metadata).map(({ key, value }) => (
                <li key={key}>
                  {key}: {value ?? t("hidden")}
                </li>
              ))}
            </ul>
          ),
        },
      ]}
      rows={rows}
      rowId={(row) => row.name}
    />
  );
}
