import { ApiClientError } from "@/lib/api/errors";

/** An API error whose text for people is `message`. */
export function apiError(
  status: number,
  message = `Error ${status}`,
  requestId: string | null = null,
): ApiClientError {
  return new ApiClientError({
    status,
    code: "failed",
    message,
    details: null,
    requestId,
    userMessage: message,
    actionMessage: null,
    retryable: status >= 500,
  });
}
