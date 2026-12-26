"use client";

import { useTranslations } from "next-intl";

import {
  FigureTable,
  type FigureColumn,
} from "@/components/admin/insights/FigureTable";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { usePeople } from "@/components/admin/insights/use-people";
import { UsageCredentialBreakdown } from "@/components/admin/usage/CredentialBreakdown";
import type {
  UsageData,
  UsageFilters,
} from "@/components/admin/usage/use-usage-data";
import { SectionState } from "@/components/ui/SectionState";
import type { TopModelUsage, TopUserUsage } from "@/lib/api/admin-usage";

type Amounts = Pick<
  TopUserUsage,
  "input_tokens" | "output_tokens" | "estimated_cost_usd"
>;

/** Who and what causes the cost. A row narrows the whole page to it. */
export function UsagePeople({
  data,
  onFilter,
}: {
  data: UsageData;
  onFilter: (next: Partial<UsageFilters>) => void;
}) {
  const t = useTranslations("adminUsage");
  const figures = useFigures();
  const { nameOf } = usePeople();
  const { usage } = data;
  const state = {
    isLoading: usage.isPending,
    error: usage.error,
    onRetry: () => void usage.refetch(),
    emptyTitle: t("noEvents"),
  };
  const amounts: FigureColumn<Amounts>[] = [
    {
      id: "input",
      wideOnly: true,
      header: t("tokensIn"),
      align: "end",
      cell: (row) => figures.number(row.input_tokens),
    },
    {
      id: "output",
      wideOnly: true,
      header: t("tokensOut"),
      align: "end",
      cell: (row) => figures.number(row.output_tokens),
    },
    {
      id: "cost",
      header: t("cost"),
      align: "end",
      cell: (row) => figures.money(row.estimated_cost_usd),
    },
  ];
  const people: FigureColumn<TopUserUsage>[] = [
    {
      id: "person",
      header: t("person"),
      cell: (row) => <span dir="auto">{nameOf(row.user_id)}</span>,
    },
    {
      id: "events",
      wideOnly: true,
      header: t("chatEvents"),
      align: "end",
      cell: (row) => figures.number(row.questions),
    },
    ...amounts,
  ];
  const models: FigureColumn<TopModelUsage>[] = [
    {
      id: "model",
      header: t("model"),
      cell: (row) => <span dir="ltr">{row.model_name}</span>,
    },
    {
      id: "events",
      wideOnly: true,
      header: t("events"),
      align: "end",
      cell: (row) => figures.number(row.event_count),
    },
    ...amounts,
  ];

  return (
    <div className="space-y-8">
      <Section title={t("topUsers")} description={t("topHint")}>
        <SectionState {...state} isEmpty={!usage.data?.top_users.length}>
          <FigureTable
            label={t("topUsers")}
            columns={people}
            rows={usage.data?.top_users ?? []}
            rowId={(row) => row.user_id}
            onRowOpen={(row) => onFilter({ person: row.user_id })}
          />
        </SectionState>
      </Section>
      <Section title={t("topModels")}>
        <SectionState {...state} isEmpty={!usage.data?.top_models.length}>
          <FigureTable
            label={t("topModels")}
            columns={models}
            rows={usage.data?.top_models ?? []}
            rowId={(row) => row.model_name}
            onRowOpen={(row) => onFilter({ model: row.model_name })}
          />
        </SectionState>
      </Section>
      <UsageCredentialBreakdown
        providers={usage.data?.provider_breakdown ?? []}
        sources={usage.data?.credential_source_breakdown ?? []}
      />
    </div>
  );
}
