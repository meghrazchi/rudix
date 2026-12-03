import { isApiClientError } from "@/lib/api/errors";
import { failureReason } from "@/lib/api/model-credentials";
import {
  VERIFICATION_REASONS,
  type VerificationReason,
} from "@/lib/schemas/model-credentials";

// Maps a failed request to a translation key under `adminModelKeys.errors`.
// Never the backend message, never anything that came from the request body.

export type ModelKeyErrorKey =
  | "rateLimited"
  | "requiresMfa"
  | "forbidden"
  | "notEnabled"
  | "conflict"
  | "validation"
  | "unavailable"
  | "network"
  | "generic";

export function knownReason(error: unknown): VerificationReason | null {
  const reason = failureReason(error);
  return (VERIFICATION_REASONS as readonly string[]).includes(reason ?? "")
    ? (reason as VerificationReason)
    : null;
}

export function modelKeyErrorKey(error: unknown): ModelKeyErrorKey {
  if (!isApiClientError(error)) return "generic";
  if (error.status === 0) return "network";
  if (error.status === 429) return "rateLimited";
  if (error.status === 403) {
    return error.code === "step_up_requires_mfa" ? "requiresMfa" : "forbidden";
  }
  if (error.status === 404) return "notEnabled";
  if (error.status === 409) return "conflict";
  if (error.status === 422) return "validation";
  if (error.status === 503) return "unavailable";
  return "generic";
}
