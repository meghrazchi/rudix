import type { components } from "@/lib/api/generated/schema";
import type { Served } from "@/lib/api/schema-helpers";
import { apiRequest } from "@/lib/api/request";

// Multi-factor authentication (0.9.0, R09-02). The login-time routes run
// without a session (challenge token only); the others use the signed-in
// session. Step-up tokens travel in the X-Rudix-Step-Up header.

type Schemas = components["schemas"];

export type MfaStatus = Served<Schemas["MfaStatusResponse"]>;
export type MfaEnrollResponse = Served<Schemas["MfaEnrollResponse"]>;
export type MfaRecoveryCodes = Served<Schemas["MfaRecoveryCodesResponse"]>;
export type MfaStepUpResponse = Served<Schemas["MfaStepUpResponse"]>;
export type MfaChallenge = Served<Schemas["AuthMfaChallengeResponse"]>;
export type MfaSessionResponse = Schemas["AuthSessionResponse"];
export type MfaEnrolmentComplete = Schemas["MfaEnrolmentCompleteResponse"];
export type MfaErrorCode = Schemas["MfaErrorResponse"]["code"];

export const STEP_UP_HEADER = "X-Rudix-Step-Up";

/** TanStack Query key of GET /auth/mfa/status (settings, banner). */
export const MFA_STATUS_QUERY_KEY = ["auth", "mfa", "status"] as const;

export const MFA_PATHS = {
  status: "/auth/mfa/status",
  enroll: "/auth/mfa/totp/enroll",
  confirm: "/auth/mfa/totp/confirm",
  disable: "/auth/mfa/totp",
  verify: "/auth/mfa/verify",
  enrolmentStart: "/auth/mfa/enrolment/start",
  enrolmentConfirm: "/auth/mfa/enrolment/confirm",
  stepUp: "/auth/mfa/step-up",
  regenerate: "/auth/mfa/recovery-codes/regenerate",
} as const;

/** A TOTP code or a recovery code: exactly one is sent. */
export type SecondFactor =
  | { code: string; recoveryCode?: undefined }
  | { recoveryCode: string; code?: undefined };

function factorBody(factor: SecondFactor): Record<string, string> {
  return factor.recoveryCode !== undefined
    ? { recovery_code: factor.recoveryCode.trim() }
    : { code: factor.code.replace(/\s+/g, "") };
}

const PUBLIC_POST = {
  method: "POST",
  attachAuth: false,
  attachOrganizationId: false,
  credentials: "include",
  retry: false,
} as const;

export function stepUpHeaders(token: string | null | undefined): HeadersInit {
  return token ? { [STEP_UP_HEADER]: token } : {};
}

export async function getMfaStatus(): Promise<MfaStatus> {
  return apiRequest<MfaStatus>(MFA_PATHS.status, { method: "GET" });
}

export async function startTotpEnrolment(
  password: string,
): Promise<MfaEnrollResponse> {
  return apiRequest<MfaEnrollResponse>(MFA_PATHS.enroll, {
    method: "POST",
    json: { password },
    retry: false,
  });
}

export async function confirmTotpEnrolment(
  code: string,
): Promise<MfaRecoveryCodes> {
  return apiRequest<MfaRecoveryCodes>(MFA_PATHS.confirm, {
    method: "POST",
    json: { code: code.replace(/\s+/g, "") },
    retry: false,
  });
}

export async function requestStepUp(
  factor: SecondFactor,
): Promise<MfaStepUpResponse> {
  return apiRequest<MfaStepUpResponse>(MFA_PATHS.stepUp, {
    method: "POST",
    json: factorBody(factor),
    retry: false,
  });
}

export async function regenerateRecoveryCodes(
  stepUpToken?: string | null,
): Promise<MfaRecoveryCodes> {
  return apiRequest<MfaRecoveryCodes>(MFA_PATHS.regenerate, {
    method: "POST",
    headers: stepUpHeaders(stepUpToken),
    retry: false,
  });
}

export async function disableTotp(
  stepUpToken?: string | null,
): Promise<{ disabled: boolean }> {
  return apiRequest<{ disabled: boolean }>(MFA_PATHS.disable, {
    method: "DELETE",
    headers: stepUpHeaders(stepUpToken),
    retry: false,
  });
}

export async function verifyMfaChallenge(
  challengeToken: string,
  factor: SecondFactor,
): Promise<MfaSessionResponse> {
  return apiRequest<MfaSessionResponse>(MFA_PATHS.verify, {
    ...PUBLIC_POST,
    json: { challenge_token: challengeToken, ...factorBody(factor) },
  });
}

export async function startLoginEnrolment(
  challengeToken: string,
): Promise<MfaEnrollResponse> {
  return apiRequest<MfaEnrollResponse>(MFA_PATHS.enrolmentStart, {
    ...PUBLIC_POST,
    json: { challenge_token: challengeToken },
  });
}

export async function confirmLoginEnrolment(
  challengeToken: string,
  code: string,
): Promise<MfaEnrolmentComplete> {
  return apiRequest<MfaEnrolmentComplete>(MFA_PATHS.enrolmentConfirm, {
    ...PUBLIC_POST,
    json: { challenge_token: challengeToken, code: code.replace(/\s+/g, "") },
  });
}

export type TeamMemberMfaReset = Served<Schemas["TeamMemberMfaResetResponse"]>;

/** Owner action: remove a member's MFA (step-up applies to the owner). */
export async function resetTeamMemberMfa(
  memberId: string,
  reason: string,
): Promise<TeamMemberMfaReset> {
  return apiRequest<TeamMemberMfaReset>(
    `/team/members/${encodeURIComponent(memberId)}/mfa/reset`,
    { method: "POST", json: { reason: reason.trim() }, retry: false },
  );
}

export function recoveryCodesFile(codes: string[]): Blob {
  const body = [
    "Rudix recovery codes",
    "Each code works once. Keep them somewhere safe.",
    "",
    ...codes,
    "",
  ].join("\n");
  return new Blob([body], { type: "text/plain" });
}
