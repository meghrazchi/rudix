import { isApiClientError } from "@/lib/api/errors";
import { runWithStepUpToken } from "@/lib/auth/step-up-context";

export { STEP_UP_HEADER, runWithStepUpToken } from "@/lib/auth/step-up-context";

// Step-up for sensitive actions (0.9.0, R09-02). A guarded request answers
// 403 step_up_required; the caller asks the user for a code, gets a
// single-use token from POST /auth/mfa/step-up, and retries once with it.

export function isStepUpRequiredError(error: unknown): boolean {
  return (
    isApiClientError(error) &&
    error.status === 403 &&
    error.code === "step_up_required"
  );
}

export function isStepUpRequiresMfaError(error: unknown): boolean {
  return (
    isApiClientError(error) &&
    error.status === 403 &&
    error.code === "step_up_requires_mfa"
  );
}

export class StepUpCancelledError extends Error {
  constructor() {
    super("Step-up was cancelled");
    this.name = "StepUpCancelledError";
  }
}

export function isStepUpCancelledError(error: unknown): boolean {
  return error instanceof StepUpCancelledError;
}

/** Resolves to a step-up token, or null when the user cancels. */
export type StepUpPrompt = () => Promise<string | null>;

/**
 * Run `action`; on 403 step_up_required, prompt once and retry once with the
 * token in X-Rudix-Step-Up. A cancelled prompt rejects StepUpCancelledError.
 */
export async function withStepUpRetry<T>(
  action: () => Promise<T>,
  prompt: StepUpPrompt,
): Promise<T> {
  try {
    return await action();
  } catch (error) {
    if (!isStepUpRequiredError(error)) {
      throw error;
    }
    const token = await prompt();
    if (!token) {
      throw new StepUpCancelledError();
    }
    return runWithStepUpToken(token, action);
  }
}
