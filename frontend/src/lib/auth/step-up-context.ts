import type { ApiRequestOptions } from "@/lib/api/request";

// 0.9.0 (R09-02): the step-up token for the request started inside
// runWithStepUpToken. JavaScript runs that call synchronously up to the first
// await, and apiRequest reads the token before its own first await, so only
// the request started by `fn` carries the header.

export const STEP_UP_HEADER = "X-Rudix-Step-Up";

let activeToken: string | null = null;

export function runWithStepUpToken<T>(
  token: string | null,
  fn: () => Promise<T>,
): Promise<T> {
  const previous = activeToken;
  activeToken = token;
  try {
    return fn();
  } finally {
    activeToken = previous;
  }
}

export function withActiveStepUpHeader(
  options: ApiRequestOptions,
): ApiRequestOptions {
  if (!activeToken) {
    return options;
  }
  const headers = new Headers(options.headers);
  if (!headers.has(STEP_UP_HEADER)) {
    headers.set(STEP_UP_HEADER, activeToken);
  }
  return { ...options, headers };
}
