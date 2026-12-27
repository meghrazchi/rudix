"use client";

import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { AutomationFacts } from "@/components/automations/mine/AutomationFacts";
import { AutomationHistory } from "@/components/automations/mine/AutomationHistory";
import type { MineActions } from "@/components/automations/mine/MineTab";
import { RunProgress } from "@/components/automations/mine/RunProgress";
import { useRunNow } from "@/components/automations/mine/use-run-now";
import { recipeOf } from "@/components/automations/shared/recipes";
import { useAutomationList } from "@/components/automations/shared/use-automations";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import {
  useOutcomeText,
  useStateText,
} from "@/components/automations/shared/use-state-text";
import {
  useMayToggle,
  useToggle,
} from "@/components/automations/shared/use-toggle";
import { EmptyState } from "@/components/states/EmptyState";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import type { Automation } from "@/lib/api/automations";

type Actions = MineActions & {
  onOpenResult: (resultId: string) => void;
};

/** One automation: what it does, why it waits, its results, and its actions. */
function Detail({
  automation,
  isOn,
  onClose,
  onEdit,
  onDelete,
  onOpenResult,
}: Actions & {
  automation: Automation;
  /** Automations run in this organization at the moment. */
  isOn: boolean;
  onClose: () => void;
}) {
  const t = useTranslations("automations.detail");
  const errorText = useErrorText();
  const outcomeText = useOutcomeText();
  const state = useStateText()(automation);
  const toggle = useToggle();
  const mayToggle = useMayToggle();
  const run = useRunNow(automation.id);
  const recipe = recipeOf(automation.recipe_key);
  const isPaused = automation.status === "paused";
  const needsAttention = state.tone === "warning";
  const why = isPaused ? automation.pause_reason : automation.last_outcome;
  return (
    <Drawer
      open
      size="lg"
      onClose={onClose}
      title={automation.name}
      description={<StateText {...state} />}
      footer={
        <>
          <Button variant="ghost" onClick={() => onDelete(automation)}>
            {t("delete")}
          </Button>
          {recipe ? (
            <Button onClick={() => onEdit(automation, recipe)}>
              {t("edit")}
            </Button>
          ) : null}
          {mayToggle(automation) ? (
            <Button
              variant={isPaused ? "primary" : "secondary"}
              loading={toggle.isPending}
              onClick={() => toggle.mutate(automation)}
            >
              {t(isPaused ? "resume" : "pause")}
            </Button>
          ) : null}
          {isOn && !isPaused ? (
            <Button variant="primary" loading={run.isBusy} onClick={run.start}>
              {t("run")}
            </Button>
          ) : null}
        </>
      }
    >
      <div className="space-y-6">
        {why && (isPaused || needsAttention) ? (
          <Notice tone={needsAttention ? "warning" : "info"}>
            {outcomeText(why)}
          </Notice>
        ) : null}
        {automation.unused && !isPaused ? (
          <Notice tone="info">{t("unused")}</Notice>
        ) : null}
        {toggle.error ? (
          <Notice tone="danger">{errorText(toggle.error)}</Notice>
        ) : null}
        <RunProgress run={run} onOpenResult={onOpenResult} />
        <AutomationFacts automation={automation} />
        <AutomationHistory
          automationId={automation.id}
          onOpenResult={onOpenResult}
        />
      </div>
    </Drawer>
  );
}

/** The automation of a link; it may be gone, or belong to someone else. */
export function AutomationDrawer({
  automationId,
  onClose,
  onMissing,
  ...actions
}: Actions & {
  automationId: string;
  onClose: () => void;
  /** Leaves a link that leads nowhere for the list. */
  onMissing: () => void;
}) {
  const t = useTranslations("automations");
  const list = useAutomationList();
  const automation = list.data?.items.find((row) => row.id === automationId);
  if (automation) {
    return (
      <Detail
        automation={automation}
        isOn={list.data?.switch === "on"}
        onClose={onClose}
        {...actions}
      />
    );
  }
  return (
    <Drawer open size="lg" onClose={onClose} title={t("title")}>
      <SectionState
        isLoading={list.isLoading}
        error={list.error}
        onRetry={() => void list.refetch()}
      >
        <EmptyState
          title={t("detail.missing")}
          description={t("detail.missingHint")}
          action={<Button onClick={onMissing}>{t("detail.toMine")}</Button>}
        />
      </SectionState>
    </Drawer>
  );
}
