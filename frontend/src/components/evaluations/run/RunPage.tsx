"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { When } from "@/components/admin/kit/When";
import { RunActions } from "@/components/evaluations/run/RunActions";
import { RunNotice } from "@/components/evaluations/run/RunNotice";
import { RunQuestions } from "@/components/evaluations/run/RunQuestions";
import { useRunTitle } from "@/components/evaluations/runs/use-run-title";
import { overallScore } from "@/components/evaluations/shared/recent-results";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import {
  Change,
  RunState,
  useScoreText,
} from "@/components/evaluations/shared/words";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { DetailTemplate } from "@/components/templates/DetailTemplate";
import { SectionState } from "@/components/ui/SectionState";
import { getRun, listRuns } from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { isActiveRun, record, text } from "@/lib/evaluations/run-format";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

const loading = () => <SkeletonBlock rows={5} />;
const RunNumbers = dynamic(
  () =>
    import("@/components/evaluations/run/RunNumbers").then(
      (module) => module.RunNumbers,
    ),
  { ssr: false, loading },
);
const RunSettings = dynamic(
  () =>
    import("@/components/evaluations/run/RunSettings").then(
      (module) => module.RunSettings,
    ),
  { ssr: false, loading },
);

/** One check: the result first, then the questions that went wrong. */
export function RunPage({ runId }: { runId: string }) {
  const t = useTranslations("evaluations.run");
  const [failure, setFailure] = useState<string | null>(null);
  const title = useRunTitle();
  const scoreText = useScoreText();
  const sets = useQuestionSets();
  const interval = useRealtimeAwareInterval(
    (query: { state: { status: string; data?: { status: string } } }) =>
      query.state.status !== "error" && isActiveRun(query.state.data?.status)
        ? 4_000
        : false,
    { covered: false },
  );
  const query = useQuery({
    queryKey: queryKeys.evaluations.run(runId),
    queryFn: () => getRun(runId),
    refetchInterval: interval,
  });
  const run = query.data;
  const setId = run?.evaluation_set_id ?? "";
  const earlier = { evaluation_set_id: setId, status: "completed", limit: 50 };
  const history = useQuery({
    queryKey: queryKeys.evaluations.runs(earlier),
    queryFn: () => listRuns(earlier),
    enabled: run?.status === "completed",
  });
  const back = { href: "/evaluations/runs", label: t("back") };

  if (!run) {
    return (
      <DetailTemplate title={t("title")} back={back}>
        <SectionState
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
        >
          {null}
        </SectionState>
      </DetailTemplate>
    );
  }

  const result = overallScore(run);
  const previous = history.data?.items.find(
    (item) => item.created_at < run.created_at && overallScore(item) !== null,
  );
  const before = previous ? overallScore(previous) : null;
  const summary = record(run.summary);
  const total = summary.question_total_count;
  const answered = summary.question_success_count;
  const set = sets.data?.items.find((item) => item.evaluation_set_id === setId);
  return (
    <DetailTemplate
      title={title({
        run_name: text(record(run.config).run_name),
        created_at: run.created_at,
      })}
      description={
        <Link
          href={`/evaluations/sets/${setId}`}
          className="app-focus rounded hover:underline"
        >
          <bdi>{set?.name ?? t("openSet")}</bdi>
        </Link>
      }
      back={back}
      status={<RunState status={run.status} outcome={run.outcome} />}
      actions={<RunActions run={run} onFailure={setFailure} />}
      notice={
        <>
          {failure ? <Notice tone="danger">{failure}</Notice> : null}
          <RunNotice run={run} />
        </>
      }
      facts={[
        { label: t("result"), value: scoreText(result) },
        {
          label: t("change"),
          value: (
            <Change
              value={
                result === null || before === null ? null : result - before
              }
            />
          ),
        },
        {
          label: t("answered"),
          value:
            typeof total === "number" && typeof answered === "number"
              ? t("answeredOf", { answered, total })
              : "-",
        },
        {
          label: t("started"),
          value: <When value={run.started_at ?? run.created_at} />,
        },
      ]}
      tabsLabel={t("title")}
      tabs={[
        {
          id: "questions",
          label: t("tabs.questions"),
          content: <RunQuestions run={run} />,
        },
        {
          id: "numbers",
          label: t("tabs.numbers"),
          content: <RunNumbers run={run} />,
        },
        {
          id: "settings",
          label: t("tabs.settings"),
          content: <RunSettings run={run} />,
        },
      ]}
    />
  );
}
