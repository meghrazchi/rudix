import { apiRequest } from "@/lib/api/request";
import {
  orgEmbeddingChangeSchema,
  orgEmbeddingStatusSchema,
  type OrgEmbeddingChange,
  type OrgEmbeddingStatus,
} from "@/lib/schemas/org-embedding";

// Owner-only; 404 while organization keys are off.
export const ORG_EMBEDDING_PATH = "/admin/vector-index/embedding";

export async function getOrgEmbedding(): Promise<OrgEmbeddingStatus> {
  const data = await apiRequest<unknown>(ORG_EMBEDDING_PATH);
  return orgEmbeddingStatusSchema.parse(data);
}

export async function changeOrgEmbedding(input: {
  provider: string;
  model: string;
}): Promise<OrgEmbeddingChange> {
  const data = await apiRequest<unknown>(ORG_EMBEDDING_PATH, {
    method: "PUT",
    json: input,
    retry: false,
  });
  return orgEmbeddingChangeSchema.parse(data);
}
