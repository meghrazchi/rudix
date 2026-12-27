import { SetPage } from "@/components/evaluations/set-detail/SetPage";

type Props = { params: Promise<{ setId: string }> };

export default async function EvaluationSetRoutePage({ params }: Props) {
  const { setId } = await params;
  return <SetPage setId={setId} />;
}
