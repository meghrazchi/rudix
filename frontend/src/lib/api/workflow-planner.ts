import { apiRequest } from "@/lib/api/request";
import type { components } from "@/lib/api/generated/schema";

type Schemas = components["schemas"];

export type WorkflowType = Schemas["WorkflowReport"]["workflow_type"];

export type WorkflowDocument = Schemas["WorkflowDocument"];

/** Documents that fit a task, the best match first. */
export async function findWorkflowDocuments(
  question: string,
): Promise<WorkflowDocument[]> {
  const { documents } = await apiRequest<Schemas["WorkflowDocumentsResponse"]>(
    "/agent/workflows/documents",
    { method: "POST", json: { question }, authRetry: "safe" },
  );
  return documents;
}
