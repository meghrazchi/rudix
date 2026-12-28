import type { FeedbackCategory } from "@/lib/api/feedback";
import type {
  FeedbackReviewListParams,
  FeedbackReviewStatus,
  FeedbackSeverity,
} from "@/lib/api/feedback-review";

export type FeedbackFilters = Omit<
  FeedbackReviewListParams,
  "limit" | "offset" | "workspace_id"
>;

export const REVIEW_STATUSES = [
  "new",
  "triaged",
  "accepted",
  "needs_document_update",
  "needs_prompt_retrieval_fix",
  "converted_to_evaluation",
  "resolved",
  "rejected",
  "duplicate",
] as const satisfies readonly FeedbackReviewStatus[];
export type ReviewStatus = (typeof REVIEW_STATUSES)[number];

export const SEVERITIES = [
  "high",
  "medium",
  "low",
] as const satisfies readonly FeedbackSeverity[];

export const REASONS = [
  "wrong_citation",
  "hallucination",
  "outdated_source",
  "missing_document",
  "unsafe_content",
  "other",
] as const;

export const CATEGORIES = [
  "wrong_answer",
  "bad_citation",
  "missing_citation",
  "missing_source",
  "outdated_source",
  "hallucination_risk",
  "conflict_not_detected",
  "unclear_answer",
  "missing_information",
  "low_confidence",
  "unsafe_response",
  "stale_source",
  "conflicting_source",
  "not_enough_detail",
  "should_have_said_not_found",
] as const satisfies readonly FeedbackCategory[];

/** Older entries carry an earlier name for the same status. */
const FORMER_NAMES: Partial<Record<FeedbackReviewStatus, ReviewStatus>> = {
  fixed: "resolved",
  eval_created: "converted_to_evaluation",
  needs_document: "needs_document_update",
};

export function currentStatus(status: FeedbackReviewStatus): ReviewStatus {
  return FORMER_NAMES[status] ?? (status as ReviewStatus);
}
