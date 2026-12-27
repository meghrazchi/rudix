"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { RunsTable } from "@/components/evaluations/runs/RunsTable";
import { QuestionsTab } from "@/components/evaluations/set-detail/QuestionsTab";
import {
  SetMenu,
  type SetMessage,
} from "@/components/evaluations/set-detail/SetMenu";
import { CheckQualityButton } from "@/components/evaluations/shared/CheckQualityButton";
import { LastChecked } from "@/components/evaluations/shared/LastChecked";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import { useRecentResults } from "@/components/evaluations/shared/use-recent-results";
import { Change, useScoreText } from "@/components/evaluations/shared/words";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { DetailTemplate } from "@/components/templates/DetailTemplate";
import { SectionState } from "@/components/ui/SectionState";

const PassMarksTab = dynamic(
  () =>
    import("@/components/evaluations/pass-marks/PassMarksTab").then(
      (module) => module.PassMarksTab,
    ),
  { ssr: false, loading: () => <SkeletonBlock rows={5} /> },
);

/** One question set: its questions, its checks and what counts as good enough. */
export function SetPage({ setId }: { setId: string }) {
  const t = useTranslations("evaluations.set");
  const [message, setMessage] = useState<SetMessage | null>(null);
  const scoreText = useScoreText();
  const sets = useQuestionSets();
  const recent = useRecentResults();
  const back = { href: "/evaluations", label: t("back") };
  const set = sets.data?.items.find((item) => item.evaluation_set_id === setId);

  if (!set) {
    return (
      <DetailTemplate title={t("title")} back={back}>
        <SectionState
          isLoading={sets.isLoading}
          error={sets.error}
          onRetry={() => void sets.refetch()}
          isEmpty
          emptyTitle={t("notFound")}
          emptyDescription={t("notFoundHint")}
        >
          {null}
        </SectionState>
      </DetailTemplate>
    );
  }

  const result = recent.results.get(setId);
  return (
    <DetailTemplate
      title={set.name}
      description={set.description}
      back={back}
      actions={
        <>
          <SetMenu set={set} onMessage={setMessage} />
          <CheckQualityButton setId={setId} />
        </>
      }
      facts={[
        {
          label: t("lastResult"),
          value:
            typeof result?.score === "number" ? (
              <span className="inline-flex flex-wrap items-center gap-2">
                {scoreText(result.score)}
                {result.change === null ? null : (
                  <Change value={result.change} />
                )}
              </span>
            ) : (
              "-"
            ),
        },
        {
          label: t("lastChecked"),
          value: <LastChecked setId={setId} recent={recent} />,
        },
        {
          label: t("version"),
          value:
            set.status === "draft"
              ? t("notPublished")
              : t("publishedVersion", { version: set.version }),
        },
      ]}
      tabsLabel={t("title")}
      tabs={[
        {
          id: "questions",
          label: t("tabs.questions"),
          count: set.question_count,
          content: <QuestionsTab setId={setId} setName={set.name} />,
        },
        {
          id: "runs",
          label: t("tabs.runs"),
          content: <RunsTable setId={setId} />,
        },
        {
          id: "pass-marks",
          label: t("tabs.passMarks"),
          content: <PassMarksTab setId={setId} />,
        },
      ]}
      notice={
        message ? (
          <Notice tone={message.tone} onDismiss={() => setMessage(null)}>
            {message.text}
          </Notice>
        ) : null
      }
    />
  );
}
