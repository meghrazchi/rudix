"use client";

import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import {
  recipeOf,
  type RecipeKey,
} from "@/components/automations/shared/recipes";
import { useAutomationList } from "@/components/automations/shared/use-automations";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import { useScheduleText } from "@/components/automations/shared/use-schedule-text";
import { useStateText } from "@/components/automations/shared/use-state-text";
import {
  useMayToggle,
  useToggle,
} from "@/components/automations/shared/use-toggle";
import type { Automation } from "@/lib/api/automations";

export type MineActions = {
  /** Only for kinds the card knows. */
  onEdit: (automation: Automation, recipe: RecipeKey) => void;
  onDelete: (automation: Automation) => void;
};

/** The person's own automations with when they run and how they are. */
export function MineTab({
  onOpen,
  onEdit,
  onDelete,
}: MineActions & { onOpen: (automationId: string) => void }) {
  const t = useTranslations("automations");
  const errorText = useErrorText();
  const scheduleText = useScheduleText();
  const stateText = useStateText();
  const mayToggle = useMayToggle();
  const toggle = useToggle();
  const list = useAutomationList();
  const limits = list.data?.limits;
  return (
    <div className="space-y-4">
      {toggle.error ? (
        <Notice tone="danger">{errorText(toggle.error)}</Notice>
      ) : null}
      <AdminTable<Automation>
        label={t("tabs.mine")}
        columnChoice={false}
        rows={list.data?.items ?? []}
        rowId={(row) => row.id}
        rowLabel={(row) => row.name}
        onRowOpen={(row) => onOpen(row.id)}
        rowActions={(row) => {
          const recipe = recipeOf(row.recipe_key);
          return [
            ...(mayToggle(row)
              ? [
                  {
                    label: t(
                      row.status === "paused"
                        ? "detail.resume"
                        : "detail.pause",
                    ),
                    disabled: toggle.isPending,
                    onSelect: () => toggle.mutate(row),
                  },
                ]
              : []),
            ...(recipe
              ? [
                  {
                    label: t("detail.edit"),
                    onSelect: () => onEdit(row, recipe),
                  },
                ]
              : []),
            {
              label: t("detail.delete"),
              danger: true,
              onSelect: () => onDelete(row),
            },
          ];
        }}
        isLoading={list.isLoading}
        error={list.error}
        onRetry={() => void list.refetch()}
        columns={[
          {
            id: "name",
            header: t("results.name"),
            cell: (row) => <bdi>{row.name}</bdi>,
          },
          {
            id: "when",
            header: t("mine.when"),
            cell: (row) => scheduleText(row.schedule),
          },
          {
            id: "last",
            header: t("mine.last"),
            cell: (row) => (
              <When value={row.last_news_at} empty={t("mine.never")} />
            ),
          },
          {
            id: "state",
            header: t("mine.state"),
            cell: (row) => <StateText {...stateText(row)} />,
          },
        ]}
      />
      {limits ? (
        <p className="text-app-ink-subtle text-sm">
          {t("mine.limits", limits)}
        </p>
      ) : null}
    </div>
  );
}
