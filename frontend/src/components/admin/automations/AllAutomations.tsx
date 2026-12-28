"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useAdminAutomations } from "@/components/admin/automations/use-admin-automations";
import { useFigures } from "@/components/admin/insights/use-figures";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { recipeOf } from "@/components/automations/shared/recipes";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import {
  useOutcomeText,
  useStateText,
} from "@/components/automations/shared/use-state-text";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import {
  pauseAdminAutomation,
  takeOverAutomation,
  type AdminAutomation,
} from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";

const ACTIONS = {
  pause: {
    title: "pauseTitle",
    hint: "pauseHint",
    confirm: "pause",
    run: pauseAdminAutomation,
  },
  takeOver: {
    title: "takeTitle",
    hint: "takeHint",
    confirm: "takeOver",
    run: takeOverAutomation,
  },
} as const;
type Asked = { action: keyof typeof ACTIONS; row: AdminAutomation };

/** Nobody can turn it on any more, so an admin may continue it. */
const isOrphan = (row: AdminAutomation) =>
  row.owner_id === null ||
  row.pause_reason === "owner_left" ||
  row.pause_reason === "owner_not_allowed";

/** Automations of all people, without their settings and results. */
export function AllAutomations() {
  const t = useTranslations("adminAutomations");
  const recipes = useTranslations("automations.recipes");
  const client = useQueryClient();
  const errorText = useErrorText();
  const stateText = useStateText();
  const outcomeText = useOutcomeText();
  const { money, number } = useFigures();
  const { read, write } = useUrlState();
  const attention = read("show") === "attention";
  const list = useAdminAutomations(attention);
  const [asked, setAsked] = useState<Asked | null>(null);
  const [taken, setTaken] = useState<AdminAutomation | null>(null);
  const act = useMutation<unknown, Error, Asked>({
    mutationFn: ({ action, row }) => ACTIONS[action].run(row.id),
    onSuccess: async (_, { action, row }) => {
      await Promise.all([
        client.invalidateQueries({
          queryKey: queryKeys.admin.automations("list"),
        }),
        client.invalidateQueries({ queryKey: queryKeys.automations.list }),
      ]);
      setAsked(null);
      setTaken(action === "takeOver" ? row : null);
    },
  });
  const ask = (next: Asked) => {
    act.reset();
    setAsked(next);
  };
  const texts = asked ? ACTIONS[asked.action] : null;

  return (
    <Section title={t("list")} description={t("listHint")}>
      <div className="space-y-4">
        {taken ? (
          <Notice
            tone="success"
            onDismiss={() => setTaken(null)}
            action={
              <Button
                size="sm"
                href={`/automations?automation=${encodeURIComponent(taken.id)}`}
              >
                {t("openTaken")}
              </Button>
            }
          >
            {t("taken", { name: taken.name })}
          </Notice>
        ) : null}
        <AdminTable<AdminAutomation>
          label={t("list")}
          columnChoice={false}
          rows={list.rows}
          rowId={(row) => row.id}
          rowLabel={(row) => row.name}
          filters={[
            {
              id: "show",
              label: t("show"),
              value: attention ? "attention" : null,
              options: [{ value: "attention", label: t("attention") }],
              onChange: (value) => write({ show: value }),
            },
          ]}
          rowActions={(row) => [
            ...(row.status === "active"
              ? [
                  {
                    label: t("pause"),
                    onSelect: () => ask({ action: "pause", row }),
                  },
                ]
              : []),
            ...(isOrphan(row)
              ? [
                  {
                    label: t("takeOver"),
                    onSelect: () => ask({ action: "takeOver", row }),
                  },
                ]
              : []),
          ]}
          isLoading={list.isLoading}
          error={list.error}
          onRetry={() => void list.refetch()}
          emptyTitle={t("emptyTitle")}
          emptyDescription={t("emptyHint")}
          paging={
            list.hasNextPage
              ? {
                  kind: "more",
                  shown: list.rows.length,
                  hasMore: true,
                  isLoadingMore: list.isFetchingNextPage,
                  onLoadMore: () => void list.fetchNextPage(),
                }
              : undefined
          }
          columns={[
            {
              id: "name",
              header: t("name"),
              cell: (row) => <bdi>{row.name}</bdi>,
            },
            {
              id: "type",
              header: t("type"),
              cell: (row) => {
                const recipe = recipeOf(row.recipe_key);
                return recipe ? recipes(`${recipe}.name`) : row.recipe_key;
              },
            },
            {
              id: "owner",
              header: t("owner"),
              cell: (row) => <bdi>{row.owner_name ?? t("noOwner")}</bdi>,
            },
            {
              id: "state",
              header: t("state"),
              cell: (row) => {
                const code = row.pause_reason ?? row.last_outcome;
                return (
                  <span title={code ? outcomeText(code) : undefined}>
                    <StateText {...stateText(row)} />
                  </span>
                );
              },
            },
            {
              id: "last",
              header: t("last"),
              cell: (row) => <When value={row.last_run_at} />,
            },
            {
              id: "runs",
              header: t("runs"),
              align: "end",
              cell: (row) => number(row.runs_this_month),
            },
            {
              id: "month",
              header: t("month"),
              align: "end",
              cell: (row) => money(row.cost_this_month_usd),
            },
          ]}
        />
      </div>
      {asked && texts ? (
        <ConfirmDialog
          open
          destructive={false}
          title={t(texts.title, { name: asked.row.name })}
          description={t(texts.hint)}
          confirmLabel={t(texts.confirm)}
          pending={act.isPending}
          error={errorText(act.error)}
          onClose={() => setAsked(null)}
          onConfirm={() => act.mutate(asked)}
        />
      ) : null}
    </Section>
  );
}
