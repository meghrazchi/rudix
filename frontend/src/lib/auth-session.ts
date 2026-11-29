import {
  claimRestoreAttempt,
  clearSession as clearStoredSession,
  getSession as getStoredSession,
  primeSession,
  SESSION_STORE_EVENT_NAME,
  setSession as setStoredSession,
} from "@/lib/auth/session-store";
import { publicEnv } from "@/lib/public-env";

export type AppRole =
  | "owner"
  | "admin"
  | "member"
  | "viewer"
  | "reviewer"
  | "developer"
  | "security_admin"
  | "billing_admin";

export type AuthenticatedSession = {
  userId: string;
  email: string | null;
  role: AppRole;
  organizationId: string | null;
  organizationName: string | null;
  accessToken?: string | null;
  refreshToken?: string | null;
};

export type SessionStatus = "loading" | "authenticated" | "unauthenticated";

export type SessionState = {
  status: SessionStatus;
  session: AuthenticatedSession | null;
};

export type AuthBoundaryReason =
  | "signed_out"
  | "session_expired"
  | "session_revoked"
  | "session_invalid"
  | "session_refresh_failed";

export type AuthBoundaryEventDetail = {
  reason: AuthBoundaryReason;
  preserveNextPath: boolean;
  redirectTo: string;
  occurredAt: number;
};

export const SESSION_STORAGE_KEY = "rudix.session.v1";
export const AUTH_BOUNDARY_STORAGE_KEY = "rudix.auth.boundary.v1";
export const AUTH_BOUNDARY_EVENT_NAME = "rudix:auth-boundary";
export const SESSION_STORAGE_EVENT_NAME = SESSION_STORE_EVENT_NAME;

// Every organization role the backend can return (OrganizationRole in
// backend/app/models/enums.py). Keep in sync with the AppRole union above.
export const APP_ROLES: readonly AppRole[] = [
  "owner",
  "admin",
  "member",
  "viewer",
  "reviewer",
  "developer",
  "security_admin",
  "billing_admin",
];

const VALID_ROLES: ReadonlySet<string> = new Set(APP_ROLES);

function isRole(value: unknown): value is AppRole {
  return typeof value === "string" && VALID_ROLES.has(value);
}

function isValidSession(value: unknown): value is AuthenticatedSession {
  if (typeof value !== "object" || value === null) {
    return false;
  }

  const candidate = value as Partial<AuthenticatedSession>;
  return (
    typeof candidate.userId === "string" &&
    candidate.userId.trim().length > 0 &&
    isRole(candidate.role) &&
    (candidate.email === null || typeof candidate.email === "string") &&
    (candidate.organizationId === null ||
      typeof candidate.organizationId === "string") &&
    (candidate.organizationName === null ||
      typeof candidate.organizationName === "string") &&
    (candidate.accessToken === undefined ||
      candidate.accessToken === null ||
      typeof candidate.accessToken === "string") &&
    (candidate.refreshToken === undefined ||
      candidate.refreshToken === null ||
      typeof candidate.refreshToken === "string")
  );
}

export function defaultSessionState(): SessionState {
  return {
    status: "loading",
    session: null,
  };
}

/**
 * Legacy `localStorage` key, read once as a fallback (R07-09). Kept in 1.0.0,
 * removal 1.1.0 (docs/29): Playwright specs still seed it and no release was deployed.
 */
export const LEGACY_SESSION_STORAGE_KEY = SESSION_STORAGE_KEY;
/** Dev-only `sessionStorage` key for the local sign-in fallback. */
export const DEV_SESSION_STORAGE_KEY = "rudix.session.dev.v1";

function isLegacySessionReadEnabled(): boolean {
  return (
    publicEnv(
      "NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ",
      process.env.NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ,
    ) !== "false"
  );
}

/**
 * The local sign-in fallback has no refresh cookie, so a reload could not
 * restore its session. It keeps a tab-scoped copy in `sessionStorage`. The
 * build refuses these variables in staging and production
 * (`config/build-env-validation.mjs`).
 */
export function isDevSessionPersistenceEnabled(): boolean {
  return (
    process.env.NEXT_PUBLIC_AUTH_LOCAL_FALLBACK?.trim() === "true" ||
    (process.env.NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN?.trim() ?? "") !== ""
  );
}

function parseStoredSession(raw: string | null): AuthenticatedSession | null {
  if (!raw) {
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isValidSession(parsed)) {
      return null;
    }
    const { refreshToken: _refreshToken, ...session } = parsed;
    return session;
  } catch {
    return null;
  }
}

function readDevSession(): AuthenticatedSession | null {
  if (!isDevSessionPersistenceEnabled()) {
    return null;
  }
  try {
    return parseStoredSession(
      window.sessionStorage.getItem(DEV_SESSION_STORAGE_KEY),
    );
  } catch {
    return null;
  }
}

function readLegacySession(): AuthenticatedSession | null {
  if (!isLegacySessionReadEnabled()) {
    return null;
  }
  try {
    return parseStoredSession(
      window.localStorage.getItem(LEGACY_SESSION_STORAGE_KEY),
    );
  } catch {
    return null;
  }
}

/**
 * Returns the in-memory session. When memory is empty, the first read after
 * page load (or after `clearSessionStorage`) restores the dev
 * `sessionStorage` copy or a session written to `localStorage` by 0.6.x, so
 * users signed in before the deploy stay signed in. Later reads do not look
 * at storage again, as 0.6.x read it once at startup.
 */
export function readSessionFromStorage(): AuthenticatedSession | null {
  if (typeof window === "undefined") {
    return null;
  }

  const current = getStoredSession();
  if (current) {
    return current;
  }

  if (!claimRestoreAttempt()) {
    return null;
  }
  const devSession = readDevSession();
  if (devSession) {
    primeSession(devSession);
    return devSession;
  }
  const legacySession = readLegacySession();
  if (legacySession) {
    // The dev fallback has no refresh cookie: keep the migrated session
    // reloadable through its tab-scoped copy once the legacy key is gone.
    writeDevSession(legacySession);
    primeSession(legacySession);
  }
  return legacySession;
}

/**
 * Removes the 0.6.x `localStorage` session after the first successful
 * refresh or authenticated response; memory holds the session from then on.
 */
export function discardLegacySessionStorage(): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.removeItem(LEGACY_SESSION_STORAGE_KEY);
  } catch {
    // Storage can be unavailable (private mode, blocked site data).
  }
}

function writeDevSession(session: AuthenticatedSession): void {
  if (!isDevSessionPersistenceEnabled()) {
    return;
  }
  try {
    const { refreshToken: _refreshToken, ...sanitizedSession } = session;
    window.sessionStorage.setItem(
      DEV_SESSION_STORAGE_KEY,
      JSON.stringify(sanitizedSession),
    );
  } catch {
    // Storage can be unavailable (private mode, blocked site data).
  }
}

export function writeSessionToStorage(session: AuthenticatedSession): void {
  if (typeof window === "undefined") {
    return;
  }
  writeDevSession(session);
  setStoredSession(session);
}

export function clearSessionStorage(): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.removeItem(LEGACY_SESSION_STORAGE_KEY);
    window.sessionStorage.removeItem(DEV_SESSION_STORAGE_KEY);
  } catch {
    // Storage can be unavailable (private mode, blocked site data).
  }
  clearStoredSession();
}

function normalizeNextPath(path: string | null | undefined): string | null {
  if (!path) {
    return null;
  }

  const trimmed = path.trim();
  if (!trimmed.startsWith("/")) {
    return null;
  }
  if (trimmed.startsWith("/login")) {
    return null;
  }
  return trimmed;
}

export function buildLoginRedirectUrl(params: {
  reason: AuthBoundaryReason;
  preserveNextPath: boolean;
  nextPath?: string | null;
}): string {
  const query = new URLSearchParams();
  query.set("reason", params.reason);

  if (params.preserveNextPath) {
    const normalizedNext = normalizeNextPath(params.nextPath);
    if (normalizedNext) {
      query.set("next", normalizedNext);
    }
  }

  return `/login?${query.toString()}`;
}

export function getAuthBoundaryMessageKey(
  reason: string | null | undefined,
): "signedOut" | "sessionExpired" | "sessionRevoked" | "sessionInvalid" | null {
  if (reason === "signed_out") return "signedOut";
  if (reason === "session_expired") return "sessionExpired";
  if (reason === "session_revoked") return "sessionRevoked";
  if (reason === "session_invalid" || reason === "session_refresh_failed")
    return "sessionInvalid";
  return null;
}

/** Reason stored when a value is not one of the known boundary reasons. */
const GENERIC_AUTH_BOUNDARY_REASON: AuthBoundaryReason = "session_invalid";

/**
 * Maps any value to one of the closed set of reason literals. Only these
 * literals reach browser storage: never a message, token or server text.
 */
export function toKnownBoundaryReason(value: unknown): AuthBoundaryReason {
  switch (value) {
    case "signed_out":
      return "signed_out";
    case "session_expired":
      return "session_expired";
    case "session_revoked":
      return "session_revoked";
    case "session_invalid":
      return "session_invalid";
    case "session_refresh_failed":
      return "session_refresh_failed";
    default:
      return GENERIC_AUTH_BOUNDARY_REASON;
  }
}

export function emitAuthBoundaryEvent(params: {
  reason: AuthBoundaryReason;
  preserveNextPath: boolean;
  nextPath?: string | null;
}): AuthBoundaryEventDetail {
  const reason = toKnownBoundaryReason(params.reason);
  const preserveNextPath = params.preserveNextPath === true;
  const redirectTo = buildLoginRedirectUrl({
    reason,
    preserveNextPath,
    nextPath: params.nextPath,
  });

  const detail: AuthBoundaryEventDetail = {
    reason,
    preserveNextPath,
    redirectTo,
    occurredAt: Date.now(),
  };

  if (typeof window === "undefined") {
    return detail;
  }

  try {
    window.dispatchEvent(
      new CustomEvent<AuthBoundaryEventDetail>(AUTH_BOUNDARY_EVENT_NAME, {
        detail,
      }),
    );
    window.localStorage.setItem(
      AUTH_BOUNDARY_STORAGE_KEY,
      // Built field by field: the reason is an allowlisted literal and the
      // other fields are a boolean, a login path and a timestamp.
      JSON.stringify({
        reason,
        preserveNextPath,
        redirectTo,
        occurredAt: detail.occurredAt,
        nonce: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
      }),
    );
  } catch {
    // Ignore browser storage/event failures.
  }

  return detail;
}

export function subscribeAuthBoundaryEvents(
  onBoundaryEvent: (event: AuthBoundaryEventDetail) => void,
): () => void {
  if (typeof window === "undefined") {
    return () => {};
  }

  function onWindowEvent(event: Event): void {
    const custom = event as CustomEvent<AuthBoundaryEventDetail>;
    if (!custom.detail) {
      return;
    }
    onBoundaryEvent(custom.detail);
  }

  function onStorageEvent(event: StorageEvent): void {
    if (event.key !== AUTH_BOUNDARY_STORAGE_KEY || !event.newValue) {
      return;
    }

    try {
      const parsed = JSON.parse(
        event.newValue,
      ) as Partial<AuthBoundaryEventDetail>;
      if (
        typeof parsed.reason !== "string" ||
        typeof parsed.preserveNextPath !== "boolean" ||
        typeof parsed.redirectTo !== "string" ||
        typeof parsed.occurredAt !== "number"
      ) {
        return;
      }

      onBoundaryEvent({
        reason: toKnownBoundaryReason(parsed.reason),
        preserveNextPath: parsed.preserveNextPath,
        redirectTo: parsed.redirectTo,
        occurredAt: parsed.occurredAt,
      });
    } catch {
      // Ignore malformed events.
    }
  }

  window.addEventListener(
    AUTH_BOUNDARY_EVENT_NAME,
    onWindowEvent as EventListener,
  );
  window.addEventListener("storage", onStorageEvent);

  return () => {
    window.removeEventListener(
      AUTH_BOUNDARY_EVENT_NAME,
      onWindowEvent as EventListener,
    );
    window.removeEventListener("storage", onStorageEvent);
  };
}
