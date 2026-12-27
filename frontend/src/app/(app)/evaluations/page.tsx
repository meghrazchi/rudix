import { redirect } from "next/navigation";

import { SetsPage } from "@/components/evaluations/sets/SetsPage";

type Props = {
  searchParams: Promise<{ runId?: string | string[] }>;
};

export default async function EvaluationsRoutePage({ searchParams }: Props) {
  const { runId } = await searchParams;
  // Saved links from before runs had a page of their own.
  if (typeof runId === "string" && runId) {
    redirect(`/evaluations/runs/${encodeURIComponent(runId)}`);
  }
  return <SetsPage />;
}
