"use client";

import { useMemo } from "react";
import { useSearchParams } from "next/navigation";

import { PipelineRun } from "@/components/pipeline/PipelineRun";
import { PipelineStart } from "@/components/pipeline/PipelineStart";
import { parsePipelineExplorerQuery } from "@/lib/pipeline-links";

/** Choose a document or a question, then follow its steps. */
export function RagPipelinePage() {
  const searchParams = useSearchParams();
  const context = useMemo(
    () => parsePipelineExplorerQuery(searchParams),
    [searchParams],
  );
  return context.hasContext ? (
    <PipelineRun context={context} />
  ) : (
    <PipelineStart />
  );
}
