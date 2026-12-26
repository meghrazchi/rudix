import { RunPage } from "@/components/evaluations/run-center/RunPage";

type EvaluationRunDetailRoutePageProps = {
  params: Promise<{
    runId: string;
  }>;
};

export default async function EvaluationRunDetailRoutePage({
  params,
}: EvaluationRunDetailRoutePageProps) {
  const { runId } = await params;

  return <RunPage runId={runId} />;
}
