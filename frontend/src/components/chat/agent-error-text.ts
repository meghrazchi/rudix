/** Stable codes of a stopped agent run that have a text under `chat.page.agentError`. */
const KNOWN_CODES = new Set([
  "approval_required",
  "authorization_failed",
  "budget_exceeded",
  "cancelled",
  "final_answer_failed",
  "internal_error",
  "principal_revoked",
  "provider_error",
  "rate_limit_exceeded",
  "rate_limiter_unavailable",
  "tool_unavailable",
  "validation_failed",
  "worker_lost",
]);

/** Why the run stopped, in the reader's language; a new code keeps the server text. */
export function agentErrorText(
  error: { code?: string; message: string },
  t: (key: string) => string,
): string {
  return error.code !== undefined && KNOWN_CODES.has(error.code)
    ? t(`agentError.${error.code}`)
    : error.message;
}
