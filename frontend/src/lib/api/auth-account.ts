import type { components } from "@/lib/api/generated/schema";
import type { Served } from "@/lib/api/schema-helpers";
import { isApiClientError } from "@/lib/api/errors";
import { apiRequest } from "@/lib/api/request";

// Account verification and password reset (0.9.0, R09-01). Signed-out pages
// call these without a session: no bearer token, no organisation header.

type Schemas = components["schemas"];

export type AccountRequestAcceptedResponse = Served<
  Schemas["AccountRequestAcceptedResponse"]
>;
export type ResetPasswordResponse = Served<Schemas["ResetPasswordResponse"]>;
export type VerifyEmailResponse = Served<Schemas["VerifyEmailResponse"]>;
export type PasswordViolationCode =
  Schemas["PasswordPolicyError"]["violations"][number];

export const AUTH_ACCOUNT_PATHS = {
  forgotPassword: "/auth/forgot-password",
  resendVerification: "/auth/resend-verification",
  resetPassword: "/auth/reset-password",
  verifyEmail: "/auth/verify-email",
} as const;

const PUBLIC_REQUEST = {
  method: "POST",
  attachAuth: false,
  attachOrganizationId: false,
  retry: false,
} as const;

export async function requestPasswordReset(
  email: string,
): Promise<AccountRequestAcceptedResponse> {
  return apiRequest<AccountRequestAcceptedResponse>(
    AUTH_ACCOUNT_PATHS.forgotPassword,
    { ...PUBLIC_REQUEST, json: { email: email.trim() } },
  );
}

export async function resendVerificationEmail(
  email: string,
): Promise<AccountRequestAcceptedResponse> {
  return apiRequest<AccountRequestAcceptedResponse>(
    AUTH_ACCOUNT_PATHS.resendVerification,
    { ...PUBLIC_REQUEST, json: { email: email.trim() } },
  );
}

export async function resetPassword(
  token: string,
  newPassword: string,
): Promise<ResetPasswordResponse> {
  return apiRequest<ResetPasswordResponse>(AUTH_ACCOUNT_PATHS.resetPassword, {
    ...PUBLIC_REQUEST,
    json: { token, new_password: newPassword },
  });
}

export async function verifyEmail(token: string): Promise<VerifyEmailResponse> {
  return apiRequest<VerifyEmailResponse>(AUTH_ACCOUNT_PATHS.verifyEmail, {
    ...PUBLIC_REQUEST,
    json: { token },
  });
}

export type AccountErrorKind =
  | "invalid_token"
  | "policy"
  | "rate_limited"
  | "validation"
  | "generic";

export type AccountError = {
  kind: AccountErrorKind;
  violations: PasswordViolationCode[];
  retryAfterSeconds: number | null;
  requestId: string | null;
};

const VIOLATIONS: readonly PasswordViolationCode[] = [
  "too_short",
  "too_long",
  "missing_character_classes",
  "matches_email",
  "breached",
];

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** Map a failed account call to a state the pages render (never raw text). */
export function classifyAccountError(error: unknown): AccountError {
  const base: AccountError = {
    kind: "generic",
    violations: [],
    retryAfterSeconds: null,
    requestId: null,
  };
  if (!isApiClientError(error)) {
    return base;
  }
  const details = asRecord(error.details);
  const withRequest = { ...base, requestId: error.requestId };
  if (error.code === "invalid_or_expired_token") {
    return { ...withRequest, kind: "invalid_token" };
  }
  if (error.code === "password_policy_failed") {
    const raw = Array.isArray(details?.violations) ? details.violations : [];
    const violations = raw.filter((value): value is PasswordViolationCode =>
      VIOLATIONS.includes(value as PasswordViolationCode),
    );
    return { ...withRequest, kind: "policy", violations };
  }
  if (error.status === 429) {
    const seconds = Number(details?.retry_after_seconds);
    return {
      ...withRequest,
      kind: "rate_limited",
      retryAfterSeconds:
        Number.isFinite(seconds) && seconds > 0 ? seconds : null,
    };
  }
  if (error.status === 422) {
    return { ...withRequest, kind: "validation" };
  }
  return withRequest;
}

/** Read `#token=...` from a URL fragment (fragments never reach a server). */
export function readTokenFromHash(hash: string): string | null {
  const fragment = hash.startsWith("#") ? hash.slice(1) : hash;
  const token = new URLSearchParams(fragment).get("token");
  return token && token.trim() ? token.trim() : null;
}
