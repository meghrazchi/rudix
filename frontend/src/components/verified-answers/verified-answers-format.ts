import type { AppRole } from "@/lib/auth-session";
import type { StatusTextTone } from "@/components/documents/StatusText";
import type { VerifiedAnswerStatus } from "@/lib/api/verified-answers";

export const ANSWER_STATUSES: VerifiedAnswerStatus[] = [
  "draft",
  "pending_review",
  "approved",
  "published",
  "deprecated",
  "archived",
];

/** Only a status that needs someone to act gets a dot. */
export function answerTone(status: VerifiedAnswerStatus): StatusTextTone {
  if (status === "deprecated") return "danger";
  return status === "pending_review" ? "warning" : "neutral";
}

/** The comma-separated tags of an answer as a list. */
export function parseTags(tags: string | null | undefined): string[] {
  return (tags ?? "")
    .split(",")
    .map((tag) => tag.trim())
    .filter(Boolean);
}

/**
 * What a role may do with verified answers. The API decides by role
 * (backend/app/interfaces/http/verified_answers.py), not by permission name.
 */
export function answerAccess(role: AppRole | null) {
  const isAdmin = role === "owner" || role === "admin";
  const isReviewer = isAdmin || role === "reviewer";
  return { isAdmin, isReviewer, isWriter: isReviewer || role === "member" };
}
