import { ComparePage } from "@/components/evaluations/run-center/ComparePage";

type CompareRoutePageProps = {
  params: Promise<{ runId: string }>;
  searchParams: Promise<{ reference?: string }>;
};

export default async function EvaluationRunCompareRoutePage({
  params,
  searchParams,
}: CompareRoutePageProps) {
  const { runId } = await params;
  const { reference } = await searchParams;

  return <ComparePage runId={runId} initialReference={reference} />;
}
