import { AbTestPage } from "@/components/evaluations/ab-tests/AbTestPage";

type Props = { params: Promise<{ testId: string }> };

export default async function AbTestRoutePage({ params }: Props) {
  const { testId } = await params;
  return <AbTestPage testId={testId} />;
}
