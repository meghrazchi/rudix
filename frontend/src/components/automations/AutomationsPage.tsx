"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import type { CardStart } from "@/components/automations/card/card-schema";
import { MineTab } from "@/components/automations/mine/MineTab";
import { ResultsTab } from "@/components/automations/results/ResultsTab";
import { recipeOf } from "@/components/automations/shared/recipes";
import {
  useAutomationList,
  useAutomationResults,
} from "@/components/automations/shared/use-automations";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import { StartPanel } from "@/components/automations/start/StartPanel";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import { EmptyState } from "@/components/states/EmptyState";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Drawer } from "@/components/ui/Overlay";
import { Tabs } from "@/components/ui/Tabs";
import { deleteAutomation, type Automation } from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";
import { useFeatureFlags } from "@/lib/use-feature-flags";

const AutomationCard = dynamic(
  () =>
    import("@/components/automations/card/AutomationCard").then(
      (module) => module.AutomationCard,
    ),
  { ssr: false },
);
const AutomationDrawer = dynamic(
  () =>
    import("@/components/automations/mine/AutomationDrawer").then(
      (module) => module.AutomationDrawer,
    ),
  { ssr: false },
);
const ResultDrawer = dynamic(
  () =>
    import("@/components/automations/results/ResultDrawer").then(
      (module) => module.ResultDrawer,
    ),
  { ssr: false },
);

type Open =
  | { kind: "start" }
  | { kind: "card"; start: CardStart }
  | { kind: "delete"; automation: Automation };

/** Results of the automations and the automations themselves. */
function Automations() {
  const t = useTranslations("automations");
  const client = useQueryClient();
  const errorText = useErrorText();
  const { read, write } = useUrlState();
  const [open, setOpen] = useState<Open | null>(null);
  const list = useAutomationList();
  const { unreadCount } = useAutomationResults();
  const close = () => setOpen(null);

  const remove = useMutation({
    mutationFn: (automation: Automation) => deleteAutomation(automation.id),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: queryKeys.automations.all });
      close();
      write({ automation: null });
    },
  });
  const startCard = (start: CardStart) => setOpen({ kind: "card", start });
  const actions = {
    onEdit: (automation: Automation) => {
      const recipe = recipeOf(automation.recipe_key);
      // Without a known kind there is no "Edit" that could be chosen.
      if (recipe) startCard({ ...automation, recipe, automation, notes: [] });
    },
    onDelete: (automation: Automation) => {
      remove.reset();
      setOpen({ kind: "delete", automation });
    },
  };

  const state = list.data?.switch ?? "on";
  const isFirst = state === "on" && list.data?.items.length === 0;
  const resultId = read("result");
  const automationId = read("automation");

  // One layer at a time: closing a result returns to its automation.
  const overlay =
    open?.kind === "start" ? (
      <Drawer open size="lg" onClose={close} title={t("start.title")}>
        <StartPanel onStart={startCard} />
      </Drawer>
    ) : open?.kind === "card" ? (
      <AutomationCard start={open.start} onClose={close} />
    ) : open?.kind === "delete" ? (
      <ConfirmDialog
        open
        title={t("detail.deleteTitle", { name: open.automation.name })}
        description={t("detail.deleteHint")}
        confirmLabel={t("detail.delete")}
        pending={remove.isPending}
        error={errorText(remove.error)}
        onClose={close}
        onConfirm={() => remove.mutate(open.automation)}
      />
    ) : resultId ? (
      <ResultDrawer
        key={resultId}
        resultId={resultId}
        onClose={() => write({ result: null })}
        onOpenAutomation={(id) => write({ result: null, automation: id })}
      />
    ) : automationId ? (
      <AutomationDrawer
        key={automationId}
        automationId={automationId}
        onClose={() => write({ automation: null })}
        onMissing={() => write({ automation: null, tab: "mine" })}
        onOpenResult={(id) => write({ result: id })}
        {...actions}
      />
    ) : null;

  return (
    <ListTemplate
      title={t("title")}
      description={t("description")}
      actions={
        list.data && state === "on" && !isFirst ? (
          <Button variant="primary" onClick={() => setOpen({ kind: "start" })}>
            {t("new")}
          </Button>
        ) : null
      }
      summary={
        state === "on" ? null : (
          <Notice tone="warning">{t(`switch.${state}`)}</Notice>
        )
      }
      overlay={overlay}
    >
      {list.isLoading ? (
        <SkeletonBlock rows={5} />
      ) : isFirst ? (
        <StartPanel onStart={startCard} />
      ) : (
        <Tabs
          label={t("title")}
          tabs={[
            {
              id: "results",
              label: t("tabs.results"),
              count: unreadCount || undefined,
              content: <ResultsTab onOpen={(id) => write({ result: id })} />,
            },
            {
              id: "mine",
              label: t("tabs.mine"),
              content: (
                <MineTab
                  onOpen={(id) => write({ automation: id })}
                  {...actions}
                />
              ),
            },
          ]}
        />
      )}
    </ListTemplate>
  );
}

/** The page, or why there is nothing to see while the feature is off. */
export function AutomationsPage() {
  const t = useTranslations("automations");
  const { flags, isLoading } = useFeatureFlags();
  if (flags.automations === true) return <Automations />;
  return (
    <ListTemplate title={t("title")} description={t("description")}>
      {isLoading ? (
        <SkeletonBlock rows={5} />
      ) : (
        <EmptyState title={t("off")} description={t("offHint")} />
      )}
    </ListTemplate>
  );
}
