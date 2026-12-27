"use client";

import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { RunsTable } from "@/components/evaluations/runs/RunsTable";
import { CheckQualityButton } from "@/components/evaluations/shared/CheckQualityButton";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import { Tabs } from "@/components/ui/Tabs";

const ModelsTab = dynamic(
  () =>
    import("@/components/evaluations/runs/ModelsTab").then(
      (module) => module.ModelsTab,
    ),
  { ssr: false, loading: () => <SkeletonBlock rows={5} /> },
);

/** Every check of the organization, and how the model profiles compare. */
export function RunsPage() {
  const t = useTranslations("evaluations.runs");
  return (
    <ListTemplate
      title={t("title")}
      description={t("description")}
      actions={
        <>
          <Button href="/evaluations/calibration">{t("calibration")}</Button>
          <CheckQualityButton />
        </>
      }
    >
      <Tabs
        label={t("title")}
        tabs={[
          { id: "runs", label: t("tabs.runs"), content: <RunsTable /> },
          { id: "models", label: t("tabs.models"), content: <ModelsTab /> },
        ]}
      />
    </ListTemplate>
  );
}
