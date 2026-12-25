"use client";

import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import {
  FigureTable,
  type FigureColumn,
} from "@/components/admin/insights/FigureTable";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";

type UsageItem = {
  key: string;
  event_count: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
};

const SOURCE_KEYS = ["organization", "platform", "mixed", "unknown"] as const;

/** Display label for a credential source; unknown values are shown as is. */
function useSourceLabel(): (key: string) => string {
  const t = useTranslations("adminCredentialBreakdown");
  return (key) =>
    (SOURCE_KEYS as readonly string[]).includes(key)
      ? t(`source.${key as (typeof SOURCE_KEYS)[number]}`)
      : key;
}

function UsageTable({ title, items }: { title: string; items: UsageItem[] }) {
  const t = useTranslations("adminCredentialBreakdown");
  const label = useSourceLabel();
  const figures = useFigures();
  const count = (
    id: string,
    header: string,
    pick: (row: UsageItem) => number,
    format = figures.number,
  ): FigureColumn<UsageItem> => ({
    id,
    header,
    align: "end",
    cell: (row) => format(pick(row)),
  });
  return (
    <FigureTable
      label={title}
      columns={[
        {
          id: "name",
          header: title,
          cell: (row) => label(row.key),
        },
        count("events", t("events"), (row) => row.event_count),
        count(
          "tokens",
          t("tokens"),
          (row) => row.input_tokens + row.output_tokens,
        ),
        count(
          "cost",
          t("cost"),
          (row) => row.estimated_cost_usd,
          figures.money,
        ),
      ]}
      rows={items}
      rowId={(row) => row.key}
    />
  );
}

/** Usage per provider and per key source (organization or platform), R11-10. */
export function UsageCredentialBreakdown({
  providers,
  sources,
}: {
  providers: UsageItem[];
  sources: UsageItem[];
}) {
  const t = useTranslations("adminCredentialBreakdown");
  if (providers.length === 0 && sources.length === 0) return null;
  return (
    <Section title={t("title")} description={t("description")}>
      <div className="grid gap-8 xl:grid-cols-2">
        {providers.length > 0 ? (
          <UsageTable title={t("byProvider")} items={providers} />
        ) : null}
        {sources.length > 0 ? (
          <UsageTable title={t("bySource")} items={sources} />
        ) : null}
      </div>
    </Section>
  );
}

/** Event counts per key source for the provider health page, R11-10. */
export function SourceCountChips({
  breakdown,
}: {
  breakdown: Record<string, number> | undefined;
}) {
  const t = useTranslations("adminCredentialBreakdown");
  const label = useSourceLabel();
  const figures = useFigures();
  const entries = Object.entries(breakdown ?? {}).sort(([, a], [, b]) => b - a);
  if (entries.length === 0) return null;
  return (
    <Section title={t("bySource")}>
      <FactList
        facts={entries.map(([key, count]) => ({
          label: label(key),
          value: figures.number(count),
        }))}
      />
    </Section>
  );
}
