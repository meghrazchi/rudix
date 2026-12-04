import { z } from "zod";

// Owner embedding provider/model contract (1.1.0, R11-08 API). Mirrors
// backend/app/domains/vector_index/schemas/org_embedding.py. No key material.

const keySourceSchema = z.enum(["organization", "platform"]);

export const orgEmbeddingStatusSchema = z.object({
  current: z.object({
    index: z.enum(["platform", "organization"]),
    provider: z.string(),
    model: z.string(),
    vector_size: z.number().int(),
    generation: z.number().int().nullable().optional(),
    activated_at: z.string().nullable().optional(),
    key_source: keySourceSchema.nullable().optional(),
    available: z.boolean(),
  }),
  building: z
    .object({
      generation: z.number().int(),
      provider: z.string(),
      model: z.string(),
      vector_size: z.number().int(),
      documents_total: z.number().int(),
      documents_done: z.number().int(),
      started_at: z.string(),
    })
    .nullable()
    .optional(),
  providers: z.array(
    z.object({
      provider: z.string(),
      supports_embeddings: z.boolean(),
      available: z.boolean(),
      key_source: keySourceSchema.nullable().optional(),
      reason: z.string().nullable().optional(),
      models: z.array(
        z.object({ model: z.string(), vector_size: z.number().int() }),
      ),
    }),
  ),
  notice: z
    .enum(["add_embedding_key", "platform_embedding_key"])
    .nullable()
    .optional(),
  message: z.string().nullable().optional(),
});
export type OrgEmbeddingStatus = z.infer<typeof orgEmbeddingStatusSchema>;

export const orgEmbeddingChangeSchema = z.object({
  status: z.enum(["building", "unchanged"]),
  generation: z.number().int().nullable().optional(),
  provider: z.string(),
  model: z.string(),
  vector_size: z.number().int(),
});
export type OrgEmbeddingChange = z.infer<typeof orgEmbeddingChangeSchema>;
