import { ComparePage } from "@/components/evaluations/compare/ComparePage";

type Props = { params: Promise<{ runId: string }> };

export default async function EvaluationCompareRoutePage({ params }: Props) {
  const { runId } = await params;
  return <ComparePage runId={runId} />;
}
