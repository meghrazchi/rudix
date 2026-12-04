import { z } from "zod";

// Organization model keys (1.1.0, R11-11). The key is write-only: only the
// form schema below ever holds it, and no response schema has a field for it.

// "rerank" is the hosted rerank endpoint of the dedicated reranker (1.2.0, R12-03).
export const MODEL_CREDENTIAL_PROVIDERS = [
  "openai",
  "anthropic",
  "gemini",
  "rerank",
] as const;

// Providers that answer chat and embedding calls (model profile suggestions).
export const CHAT_MODEL_PROVIDERS = ["openai", "anthropic", "gemini"] as const;

// Reranker adapters a "rerank" model profile names as its provider type (R12-03).
export const RERANK_ADAPTERS = ["llm_listwise", "api", "local"] as const;
export type ModelCredentialProvider =
  (typeof MODEL_CREDENTIAL_PROVIDERS)[number];

export const VERIFICATION_REASONS = [
  "invalid_key",
  "insufficient_quota",
  "network",
  "provider_error",
  "credential_unavailable",
  "base_url_not_allowed",
] as const;
export type VerificationReason = (typeof VERIFICATION_REASONS)[number];

// Mirrors the backend: one token of key characters, 8 to 512 long.
const KEY_PATTERN = /^[A-Za-z0-9\-_.~+/=:]+$/;

export const modelKeyFormSchema = z.object({
  api_key: z
    .string()
    .trim()
    .min(8, "tooShort")
    .max(512, "tooLong")
    .regex(KEY_PATTERN, "invalidCharacters"),
  label: z.string().trim().min(1, "labelRequired").max(80, "labelTooLong"),
  base_url: z
    .string()
    .trim()
    .max(512, "baseUrlInvalid")
    .refine((value) => value === "" || /^https:\/\/[^\s/]+/i.test(value), {
      message: "baseUrlInvalid",
    }),
});
export type ModelKeyFormValues = z.infer<typeof modelKeyFormSchema>;

export const reauthPasswordSchema = z.object({
  password: z.string().min(1, "required").max(1024),
});
export type ReauthPasswordValues = z.infer<typeof reauthPasswordSchema>;

const nullableDate = z.string().nullable();

export const modelCredentialSummarySchema = z.object({
  provider: z.enum(MODEL_CREDENTIAL_PROVIDERS),
  label: z.string(),
  last4: z.string(),
  status: z.enum(["active", "invalid"]),
  base_url: z.string().nullable(),
  last_verified_at: nullableDate,
  last_used_at: nullableDate,
  last_error_code: z.string().nullable(),
  version: z.number().int(),
  created_at: z.string(),
  updated_at: z.string(),
});
export type ModelCredentialSummary = z.infer<
  typeof modelCredentialSummarySchema
>;

export const modelCredentialListSchema = z.object({
  items: z.array(modelCredentialSummarySchema),
  own_keys_only: z.boolean(),
  platform_key_fallback_enabled: z.boolean(),
});
export type ModelCredentialList = z.infer<typeof modelCredentialListSchema>;

export const modelCredentialSetResultSchema = z.object({
  outcome: z.enum(["set", "rotated", "unchanged"]),
  credential: modelCredentialSummarySchema,
});
export type ModelCredentialSetResult = z.infer<
  typeof modelCredentialSetResultSchema
>;

export const modelCredentialVerifyResultSchema = z.object({
  verified: z.boolean(),
  reason: z.enum(VERIFICATION_REASONS).nullable().optional(),
  credential: modelCredentialSummarySchema,
});
export type ModelCredentialVerifyResult = z.infer<
  typeof modelCredentialVerifyResultSchema
>;

export const modelCredentialPolicySchema = z.object({
  own_keys_only: z.boolean(),
  platform_key_fallback_enabled: z.boolean(),
});
export type ModelCredentialPolicy = z.infer<typeof modelCredentialPolicySchema>;

export const reauthResponseSchema = z.object({
  reauth_token: z.string(),
  expires_in: z.number().int(),
});
export type ReauthResponse = z.infer<typeof reauthResponseSchema>;
