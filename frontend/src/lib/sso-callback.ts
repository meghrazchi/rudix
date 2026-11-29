/**
 * SSO callback helpers (0.9.0, R09-10).
 *
 * The backend redirects to `/sso/callback?next=...&status=ok` and the page reads
 * the session through the refresh cookie. The legacy redirect (backend setting
 * `SSO_CALLBACK_TOKEN_IN_URL=true`, deprecated 0.9.0, removal 1.1.0) still carries the session
 * in the query and is parsed by `readLegacySessionParams`.
 */

import type { AppRole, AuthenticatedSession } from "@/lib/auth-session";

export const DEFAULT_SSO_NEXT_PATH = "/dashboard";
const MAX_NEXT_LENGTH = 2048;
const ROLES: readonly AppRole[] = [
  "owner",
  "admin",
  "member",
  "viewer",
  "reviewer",
  "developer",
  "security_admin",
  "billing_admin",
];

/**
 * Accept only a relative in-app path: it starts with one `/`, has no
 * backslash, scheme, or control character. Anything else falls back to the
 * dashboard, so a crafted `next` cannot send the user to another site.
 */
export function safeNextPath(value: string | null | undefined): string {
  if (!value || value.length > MAX_NEXT_LENGTH) {
    return DEFAULT_SSO_NEXT_PATH;
  }
  if (
    !value.startsWith("/") ||
    value.startsWith("//") ||
    value.includes("\\")
  ) {
    return DEFAULT_SSO_NEXT_PATH;
  }
  for (const char of value) {
    const code = char.charCodeAt(0);
    if (code < 0x20 || code === 0x7f) {
      return DEFAULT_SSO_NEXT_PATH;
    }
  }
  try {
    const parsed = new URL(value, "https://rudix.invalid");
    if (parsed.origin !== "https://rudix.invalid") {
      return DEFAULT_SSO_NEXT_PATH;
    }
  } catch {
    return DEFAULT_SSO_NEXT_PATH;
  }
  return value;
}

function toRole(value: string | null): AppRole {
  return ROLES.includes(value as AppRole) ? (value as AppRole) : "member";
}

/** The session carried in a legacy callback URL, or `null` when it is incomplete. */
export function readLegacySessionParams(
  params: Pick<URLSearchParams, "get">,
): AuthenticatedSession | null {
  const accessToken = params.get("access_token");
  const userId = params.get("user_id");
  const email = params.get("email");
  if (!accessToken || !userId || !email) {
    return null;
  }
  return {
    userId,
    email,
    role: toRole(params.get("role")),
    organizationId: params.get("organization_id") || null,
    organizationName: params.get("organization_name") || null,
    accessToken,
    refreshToken: null,
  };
}
