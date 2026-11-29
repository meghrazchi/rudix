import { z } from "zod";

import { isApiClientError } from "@/lib/api/errors";
import { apiRequest } from "@/lib/api/request";
import {
  APP_ROLES,
  type AppRole,
  type AuthenticatedSession,
} from "@/lib/auth-session";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";
import { publicEnv } from "@/lib/public-env";

export const loginFormSchema = z.object({
  email: z
    .string()
    .trim()
    .min(1, "Email is required")
    .email("Enter a valid email address"),
  password: z
    .string()
    .min(1, "Password is required")
    .min(8, "Password must be at least 8 characters"),
});

export type LoginFormValues = z.infer<typeof loginFormSchema>;

export type LoginErrorKind =
  | "invalid_credentials"
  | "locked_account"
  | "email_not_verified"
  | "mfa_required"
  | "network_failure"
  | "not_configured"
  | "unknown";

export class LoginFlowError extends Error {
  readonly kind: LoginErrorKind;
  readonly safeMessage: string;

  constructor(kind: LoginErrorKind, safeMessage: string) {
    super(safeMessage);
    this.name = "LoginFlowError";
    this.kind = kind;
    this.safeMessage = safeMessage;
  }
}

export type AuthClientConfig = {
  providerName: string | null;
  loginUrl: string | null;
  ssoUrl: string | null;
  forgotPasswordUrl: string | null;
  localFallbackEnabled: boolean;
  localFallbackPassword: string | null;
  defaultOrganizationId: string | null;
  defaultOrganizationName: string | null;
  defaultRole: AppRole;
  defaultUserId: string | null;
  defaultAccessToken: string | null;
};

type AuthLoginResponse = {
  access_token?: string | null;
  token?: string | null;
  user_id?: string | null;
  userId?: string | null;
  sub?: string | null;
  email?: string | null;
  role?: string | null;
  organization_id?: string | null;
  organizationId?: string | null;
  organization_name?: string | null;
  organizationName?: string | null;
  // 0.9.0 (R09-02): the login response is a union on mfa_required.
  mfa_required?: boolean | null;
  challenge_token?: string | null;
  methods?: string[] | null;
  expires_in?: number | null;
  enrolment_required?: boolean | null;
  mfa_enrolment_due_at?: string | null;
};

/** Second step of a password login that needs MFA (0.9.0, R09-02). */
export type MfaLoginChallenge = {
  challengeToken: string;
  methods: Array<"totp" | "recovery_code">;
  expiresIn: number;
  /** The organisation requires MFA and the user has no factor yet. */
  enrolmentRequired: boolean;
  email: string;
};

export type LoginOutcome =
  | {
      kind: "session";
      session: AuthenticatedSession;
      mfaEnrolmentDueAt: string | null;
    }
  | { kind: "mfa"; challenge: MfaLoginChallenge };

function trimToNull(value: string | null | undefined): string | null {
  if (!value) {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function toRole(value: string | null | undefined, fallback: AppRole): AppRole {
  const normalized = trimToNull(value)?.toLowerCase();
  if (!normalized) {
    return fallback;
  }

  if ((APP_ROLES as readonly string[]).includes(normalized)) {
    return normalized as AppRole;
  }

  return fallback;
}

function normalizeProviderName(value: string | null): string {
  // getAuthClientConfig always resolves a provider name (possibly empty).
  return value!.trim().toLowerCase();
}

function deriveUserIdFromEmail(email: string): string {
  const local = email.split("@")[0]!.trim().toLowerCase();
  const sanitized = local.replace(/[^a-z0-9._-]/g, "-").replace(/-+/g, "-");
  if (sanitized.length > 0) {
    return sanitized;
  }
  return "user";
}

export function getAuthClientConfig(): AuthClientConfig {
  const runtimeConfig = getFrontendRuntimeConfig();
  const defaultRole = toRole(
    process.env.NEXT_PUBLIC_AUTH_DEFAULT_ROLE,
    "member",
  );
  const providerName =
    trimToNull(
      publicEnv(
        "NEXT_PUBLIC_AUTH_PROVIDER",
        process.env.NEXT_PUBLIC_AUTH_PROVIDER,
      ),
    ) ?? runtimeConfig.authProviderRaw;
  const normalizedProvider =
    runtimeConfig.authProvider === "other"
      ? normalizeProviderName(providerName)
      : runtimeConfig.authProvider;
  const configuredLoginUrl = trimToNull(
    publicEnv(
      "NEXT_PUBLIC_AUTH_LOGIN_URL",
      process.env.NEXT_PUBLIC_AUTH_LOGIN_URL,
    ),
  );

  return {
    providerName,
    loginUrl:
      configuredLoginUrl ??
      (normalizedProvider === "app" ? "/auth/login" : null),
    ssoUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_AUTH_SSO_URL",
        process.env.NEXT_PUBLIC_AUTH_SSO_URL,
      ),
    ),
    forgotPasswordUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_AUTH_FORGOT_PASSWORD_URL",
        process.env.NEXT_PUBLIC_AUTH_FORGOT_PASSWORD_URL,
      ),
    ),
    localFallbackEnabled:
      trimToNull(process.env.NEXT_PUBLIC_AUTH_LOCAL_FALLBACK) === "true" ||
      (configuredLoginUrl === null && process.env.NODE_ENV !== "production"),
    localFallbackPassword: trimToNull(
      process.env.NEXT_PUBLIC_AUTH_LOCAL_PASSWORD,
    ),
    defaultOrganizationId: trimToNull(
      process.env.NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_ID,
    ),
    defaultOrganizationName: trimToNull(
      process.env.NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_NAME,
    ),
    defaultRole,
    defaultUserId: trimToNull(process.env.NEXT_PUBLIC_AUTH_DEFAULT_USER_ID),
    defaultAccessToken: trimToNull(
      process.env.NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN,
    ),
  };
}

export function responseToSession(
  response: AuthLoginResponse,
  email: string,
  config: AuthClientConfig,
): AuthenticatedSession {
  const organizationId =
    trimToNull(response.organization_id) ??
    trimToNull(response.organizationId) ??
    config.defaultOrganizationId;

  return {
    userId:
      trimToNull(response.user_id) ??
      trimToNull(response.userId) ??
      trimToNull(response.sub) ??
      config.defaultUserId ??
      deriveUserIdFromEmail(email),
    email: trimToNull(response.email) ?? email,
    role: toRole(response.role, config.defaultRole),
    organizationId,
    organizationName:
      trimToNull(response.organization_name) ??
      trimToNull(response.organizationName) ??
      (organizationId ? config.defaultOrganizationName : null),
    accessToken:
      trimToNull(response.access_token) ??
      trimToNull(response.token) ??
      config.defaultAccessToken,
  };
}

function buildLocalSession(
  email: string,
  config: AuthClientConfig,
): AuthenticatedSession {
  const userId = config.defaultUserId ?? deriveUserIdFromEmail(email);
  const organizationId = config.defaultOrganizationId;

  return {
    userId,
    email,
    role: config.defaultRole,
    organizationId,
    organizationName: organizationId ? config.defaultOrganizationName : null,
    accessToken: config.defaultAccessToken,
  };
}

function ensureSessionHasAccessToken(
  session: AuthenticatedSession,
  config: AuthClientConfig,
): void {
  const provider = normalizeProviderName(config.providerName);
  if (provider !== "app") {
    return;
  }

  if (trimToNull(session.accessToken ?? null)) {
    return;
  }

  throw new LoginFlowError(
    "not_configured",
    "Sign-in is configured but no API access token is available. Set NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN or configure NEXT_PUBLIC_AUTH_LOGIN_URL to return access_token.",
  );
}

function toLoginFlowError(error: unknown): LoginFlowError {
  if (error instanceof LoginFlowError) {
    return error;
  }

  if (isApiClientError(error)) {
    // 0.9.0: verification is enforced and this address is not confirmed yet.
    if (error.status === 403 && error.code === "email_not_verified") {
      return new LoginFlowError(
        "email_not_verified",
        "Confirm your email address before signing in.",
      );
    }

    if (error.status === 401) {
      return new LoginFlowError(
        "invalid_credentials",
        "Invalid email or password.",
      );
    }

    if (
      error.status === 423 ||
      error.status === 429 ||
      error.code === "account_locked"
    ) {
      return new LoginFlowError(
        "locked_account",
        "Your account is temporarily locked. Please try again later or contact support.",
      );
    }

    if (error.status === 0 || error.status === 503) {
      return new LoginFlowError(
        "network_failure",
        "Unable to sign in right now. Check your connection and try again.",
      );
    }
  }

  return new LoginFlowError("unknown", "Sign-in failed. Please try again.");
}

function toChallenge(
  response: AuthLoginResponse,
  email: string,
): MfaLoginChallenge | null {
  const token = trimToNull(response.challenge_token);
  if (response.mfa_required !== true || !token) {
    return null;
  }
  const methods = (response.methods ?? ["totp", "recovery_code"]).filter(
    (method): method is "totp" | "recovery_code" =>
      method === "totp" || method === "recovery_code",
  );
  return {
    challengeToken: token,
    methods,
    expiresIn:
      typeof response.expires_in === "number" ? response.expires_in : 0,
    enrolmentRequired: response.enrolment_required === true,
    email,
  };
}

/** Password login; a user with a factor (or an MFA policy) gets a challenge. */
export async function startLogin(
  values: LoginFormValues,
): Promise<LoginOutcome> {
  const parsed = loginFormSchema.parse(values);
  const config = getAuthClientConfig();

  if (config.loginUrl) {
    try {
      const response = await apiRequest<AuthLoginResponse>(config.loginUrl, {
        method: "POST",
        json: {
          email: parsed.email,
          password: parsed.password,
        },
        credentials: "include",
        attachAuth: false,
        attachOrganizationId: false,
        retry: false,
      });

      const challenge = toChallenge(response, parsed.email);
      if (challenge) {
        return { kind: "mfa", challenge };
      }
      const session = responseToSession(response, parsed.email, config);
      ensureSessionHasAccessToken(session, config);
      return {
        kind: "session",
        session,
        mfaEnrolmentDueAt: trimToNull(response.mfa_enrolment_due_at),
      };
    } catch (error) {
      throw toLoginFlowError(error);
    }
  }

  if (!config.localFallbackEnabled) {
    throw new LoginFlowError(
      "not_configured",
      "Sign-in is not configured for this environment.",
    );
  }

  const expectedPassword = config.localFallbackPassword;
  if (expectedPassword && parsed.password !== expectedPassword) {
    throw new LoginFlowError(
      "invalid_credentials",
      "Invalid email or password.",
    );
  }

  if (parsed.email.toLowerCase().startsWith("locked@")) {
    throw new LoginFlowError(
      "locked_account",
      "Your account is temporarily locked. Please try again later or contact support.",
    );
  }

  const session = buildLocalSession(parsed.email, config);
  ensureSessionHasAccessToken(session, config);
  return { kind: "session", session, mfaEnrolmentDueAt: null };
}

/**
 * Password login that must end in a session (kept for existing callers): a
 * second-factor challenge is reported as LoginFlowError("mfa_required").
 */
export async function startLoginSession(
  values: LoginFormValues,
): Promise<AuthenticatedSession> {
  const outcome = await startLogin(values);
  if (outcome.kind === "mfa") {
    throw new LoginFlowError(
      "mfa_required",
      "Enter the code from your authenticator app to finish signing in.",
    );
  }
  return outcome.session;
}

/** Session from an MFA verify or enrolment response (same shape as login). */
export function sessionFromMfaResponse(
  response: AuthLoginResponse,
  email: string,
): AuthenticatedSession {
  const config = getAuthClientConfig();
  const session = responseToSession(response, email, config);
  ensureSessionHasAccessToken(session, config);
  return session;
}

export function getSsoStartHref(nextPath: string): string | null {
  const ssoUrl = getAuthClientConfig().ssoUrl;
  if (!ssoUrl) {
    return null;
  }

  try {
    const baseOrigin =
      typeof window !== "undefined"
        ? window.location.origin
        : "http://localhost";
    const parsed = new URL(ssoUrl, baseOrigin);
    if (!parsed.searchParams.has("next")) {
      parsed.searchParams.set("next", nextPath);
    }

    if (ssoUrl.startsWith("http://") || ssoUrl.startsWith("https://")) {
      return parsed.toString();
    }

    // `next` is always present by now, so the query string is never empty.
    return `${parsed.pathname}?${parsed.searchParams.toString()}`;
  } catch {
    return ssoUrl;
  }
}

export function getForgotPasswordHref(): string | null {
  return getAuthClientConfig().forgotPasswordUrl;
}

/** Built-in recovery page (0.9.0), used when no external override is set. */
export const FORGOT_PASSWORD_PATH = "/forgot-password";

export type SSODiscoveryState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "found"; redirectUrl: string; domain: string; ssoType: string }
  | { status: "not_found" }
  | { status: "error" };

export async function discoverSSOForEmail(
  email: string,
): Promise<SSODiscoveryState> {
  const trimmed = email.trim().toLowerCase();
  if (!trimmed || !trimmed.includes("@")) {
    return { status: "not_found" };
  }

  try {
    const { discoverSSO } = await import("@/lib/api/sso");
    const result = await discoverSSO(trimmed);
    if (result.sso_enabled && result.redirect_url) {
      return {
        status: "found",
        redirectUrl: result.redirect_url,
        domain: result.domain ?? "",
        ssoType: result.sso_type ?? "saml",
      };
    }
    return { status: "not_found" };
  } catch {
    return { status: "error" };
  }
}

export function getLoginProviderLabel(): string {
  const provider = getAuthClientConfig().providerName;
  if (!provider) {
    return "SSO";
  }

  return provider
    .split(/[^a-zA-Z0-9]+/)
    .filter(Boolean)
    .map((token) => token[0]?.toUpperCase() + token.slice(1).toLowerCase())
    .join(" ");
}
