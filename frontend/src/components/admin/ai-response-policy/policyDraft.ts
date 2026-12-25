import { readNumber } from "@/components/admin/kit/NumberField";
import type {
  AiResponsePolicyResponse,
  CreateAiResponsePolicyRequest,
  UpdateAiResponsePolicyRequest,
} from "@/lib/api/ai-response-policy";

export const CONFIDENCE = { min: 0, max: 1, step: 0.01 };
export const SOURCES = { min: 0, max: 100 };

const topics = (value: string) =>
  value
    .split(",")
    .map((topic) => topic.trim())
    .filter(Boolean);

export function toDraft(policy: AiResponsePolicyResponse | null) {
  // 0 is how a limit is switched off on the server; show it as "none".
  const limit = (value: number | null | undefined) =>
    value ? String(value) : "";
  return {
    name: policy?.policy_name ?? "",
    description: policy?.description ?? "",
    citations: policy?.citation_mode ?? "recommended",
    confidence: limit(policy?.min_confidence_threshold),
    unsure: policy?.no_answer_behavior ?? "warn",
    sources: limit(policy?.min_sources_required),
    stale: policy?.stale_source_behavior ?? "warn",
    blocked: policy?.blocked_topics.join(", ") ?? "",
    allowed: policy?.allowed_topics?.join(", ") ?? "",
    disclaimer: policy?.disclaimer_text ?? "",
    position: policy?.disclaimer_position ?? "prepend",
    refusal: policy?.refusal_message ?? "",
  };
}
export type PolicyDraft = ReturnType<typeof toDraft>;

/**
 * Emptying the allowed topics is not possible: the server keeps the old list
 * for "none", and an empty list would block every question.
 */
export const allowedCannotClear = (
  policy: AiResponsePolicyResponse | null,
  draft: PolicyDraft,
) =>
  Boolean(policy?.allowed_topics?.length) && topics(draft.allowed).length === 0;

export const isDraftValid = (
  policy: AiResponsePolicyResponse | null,
  draft: PolicyDraft,
) =>
  draft.name.trim() !== "" &&
  readNumber(draft.confidence, CONFIDENCE) !== undefined &&
  readNumber(draft.sources, SOURCES) !== undefined &&
  !allowedCannotClear(policy, draft);

const shared = (draft: PolicyDraft) => ({
  policy_name: draft.name.trim(),
  citation_mode: draft.citations,
  no_answer_behavior: draft.unsure,
  stale_source_behavior: draft.stale,
  blocked_topics: topics(draft.blocked),
  allowed_topics: draft.allowed.trim() ? topics(draft.allowed) : null,
  disclaimer_position: draft.position,
});

export function toCreateRequest(
  draft: PolicyDraft,
): CreateAiResponsePolicyRequest {
  return {
    ...shared(draft),
    description: draft.description.trim() || null,
    min_confidence_threshold: readNumber(draft.confidence, CONFIDENCE) ?? null,
    min_sources_required: readNumber(draft.sources, SOURCES) ?? null,
    disclaimer_text: draft.disclaimer.trim() || null,
    refusal_message: draft.refusal.trim() || null,
  };
}

/** The server reads null as "keep": an emptied field goes out as "" or 0. */
export function toUpdateRequest(
  draft: PolicyDraft,
): UpdateAiResponsePolicyRequest {
  return {
    ...shared(draft),
    description: draft.description.trim(),
    min_confidence_threshold: readNumber(draft.confidence, CONFIDENCE) ?? 0,
    min_sources_required: readNumber(draft.sources, SOURCES) ?? 0,
    disclaimer_text: draft.disclaimer.trim(),
    refusal_message: draft.refusal.trim(),
  };
}
