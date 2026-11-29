import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  AUTH_BOUNDARY_EVENT_NAME,
  AUTH_BOUNDARY_STORAGE_KEY,
  buildLoginRedirectUrl,
  clearSessionStorage,
  defaultSessionState,
  DEV_SESSION_STORAGE_KEY,
  discardLegacySessionStorage,
  emitAuthBoundaryEvent,
  getAuthBoundaryMessageKey,
  isDevSessionPersistenceEnabled,
  LEGACY_SESSION_STORAGE_KEY,
  readSessionFromStorage,
  subscribeAuthBoundaryEvents,
  writeSessionToStorage,
} from "@/lib/auth-session";

const valid = {
  userId: "u1",
  email: "u@x.test",
  role: "admin",
  organizationId: "org-1",
  organizationName: "Org",
  accessToken: "tok",
};

beforeEach(() => {
  clearSessionStorage();
  window.localStorage.clear();
  window.sessionStorage.clear();
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  clearSessionStorage();
});

describe("session restore from storage", () => {
  it("starts in the loading state", () => {
    expect(defaultSessionState()).toEqual({ status: "loading", session: null });
  });

  it("only attempts a storage restore once per page load", () => {
    expect(readSessionFromStorage()).toBeNull();
    window.localStorage.setItem(
      LEGACY_SESSION_STORAGE_KEY,
      JSON.stringify(valid),
    );
    expect(readSessionFromStorage()).toBeNull();
  });

  it("migrates a valid legacy session once and drops the refresh token", () => {
    window.localStorage.setItem(
      LEGACY_SESSION_STORAGE_KEY,
      JSON.stringify({ ...valid, refreshToken: "secret" }),
    );
    const restored = readSessionFromStorage();
    expect(restored).toEqual(valid);
    expect(restored).not.toHaveProperty("refreshToken");
    expect(readSessionFromStorage()).toEqual(valid);
    discardLegacySessionStorage();
    expect(window.localStorage.getItem(LEGACY_SESSION_STORAGE_KEY)).toBeNull();
    // Dev persistence is off, so no sessionStorage copy exists.
    expect(window.sessionStorage.getItem(DEV_SESSION_STORAGE_KEY)).toBeNull();
  });

  it("copies a migrated legacy session into the dev copy when enabled", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_LOCAL_FALLBACK", "true");
    window.localStorage.setItem(
      LEGACY_SESSION_STORAGE_KEY,
      JSON.stringify({ ...valid, refreshToken: "secret" }),
    );
    readSessionFromStorage();
    const dev = JSON.parse(
      window.sessionStorage.getItem(DEV_SESSION_STORAGE_KEY) ?? "{}",
    );
    expect(dev).toEqual(valid);
  });

  it("prefers the dev sessionStorage copy over the legacy key", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN", "dev-token");
    expect(isDevSessionPersistenceEnabled()).toBe(true);
    window.sessionStorage.setItem(
      DEV_SESSION_STORAGE_KEY,
      JSON.stringify({ ...valid, userId: "dev-user" }),
    );
    window.localStorage.setItem(
      LEGACY_SESSION_STORAGE_KEY,
      JSON.stringify(valid),
    );
    expect(readSessionFromStorage()?.userId).toBe("dev-user");
  });

  it("does not persist or read the dev copy when the fallback is off", () => {
    expect(isDevSessionPersistenceEnabled()).toBe(false);
    window.sessionStorage.setItem(
      DEV_SESSION_STORAGE_KEY,
      JSON.stringify(valid),
    );
    expect(readSessionFromStorage()).toBeNull();
    writeSessionToStorage(valid as never);
    expect(window.sessionStorage.getItem(DEV_SESSION_STORAGE_KEY)).toBe(
      JSON.stringify(valid),
    );
  });

  it("ignores the legacy key when legacy reads are disabled", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ", "false");
    window.localStorage.setItem(
      LEGACY_SESSION_STORAGE_KEY,
      JSON.stringify(valid),
    );
    expect(readSessionFromStorage()).toBeNull();
  });

  it.each([
    ["missing", null],
    ["invalid json", "{bad"],
    ["a non-object", "5"],
    ["null", "null"],
    ["a blank userId", JSON.stringify({ ...valid, userId: "  " })],
    ["an unknown role", JSON.stringify({ ...valid, role: "root" })],
    ["a numeric email", JSON.stringify({ ...valid, email: 5 })],
    [
      "an undefined org id",
      JSON.stringify({ ...valid, organizationId: undefined }),
    ],
    ["a numeric org name", JSON.stringify({ ...valid, organizationName: 5 })],
    ["a numeric access token", JSON.stringify({ ...valid, accessToken: 5 })],
    ["a numeric refresh token", JSON.stringify({ ...valid, refreshToken: 5 })],
  ])("rejects a legacy session that is %s", (_name, raw) => {
    if (raw !== null) {
      window.localStorage.setItem(LEGACY_SESSION_STORAGE_KEY, raw);
    }
    expect(readSessionFromStorage()).toBeNull();
  });

  it("accepts null tokens, email and organization", () => {
    window.localStorage.setItem(
      LEGACY_SESSION_STORAGE_KEY,
      JSON.stringify({
        userId: "u",
        role: "member",
        email: null,
        organizationId: null,
        organizationName: null,
        accessToken: null,
        refreshToken: null,
      }),
    );
    expect(readSessionFromStorage()).toMatchObject({
      userId: "u",
      organizationId: null,
    });
  });

  it("survives storage that throws on read, write and removal", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_LOCAL_FALLBACK", "true");
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(readSessionFromStorage()).toBeNull();
    expect(() => writeSessionToStorage(valid as never)).not.toThrow();
    expect(readSessionFromStorage()?.userId).toBe("u1");
    expect(() => discardLegacySessionStorage()).not.toThrow();
    expect(() => clearSessionStorage()).not.toThrow();
    expect(readSessionFromStorage()).toBeNull();
  });

  it("is inert without a window", () => {
    vi.stubGlobal("window", undefined);
    expect(readSessionFromStorage()).toBeNull();
    expect(() => writeSessionToStorage(valid as never)).not.toThrow();
    expect(() => discardLegacySessionStorage()).not.toThrow();
    expect(() => clearSessionStorage()).not.toThrow();
  });
});

describe("login redirect and boundary messages", () => {
  it("keeps a safe next path only when asked", () => {
    expect(
      buildLoginRedirectUrl({
        reason: "signed_out",
        preserveNextPath: false,
        nextPath: "/docs",
      }),
    ).toBe("/login?reason=signed_out");
    expect(
      buildLoginRedirectUrl({
        reason: "session_expired",
        preserveNextPath: true,
        nextPath: "  /docs?a=1 ",
      }),
    ).toBe("/login?reason=session_expired&next=%2Fdocs%3Fa%3D1");
    for (const nextPath of [
      null,
      undefined,
      "",
      "docs",
      "https://x.test",
      "/login?x",
    ]) {
      expect(
        buildLoginRedirectUrl({
          reason: "session_expired",
          preserveNextPath: true,
          nextPath,
        }),
      ).toBe("/login?reason=session_expired");
    }
  });

  it("maps reasons to message keys", () => {
    expect(getAuthBoundaryMessageKey("signed_out")).toBe("signedOut");
    expect(getAuthBoundaryMessageKey("session_expired")).toBe("sessionExpired");
    expect(getAuthBoundaryMessageKey("session_revoked")).toBe("sessionRevoked");
    expect(getAuthBoundaryMessageKey("session_invalid")).toBe("sessionInvalid");
    expect(getAuthBoundaryMessageKey("session_refresh_failed")).toBe(
      "sessionInvalid",
    );
    expect(getAuthBoundaryMessageKey("other")).toBeNull();
    expect(getAuthBoundaryMessageKey(null)).toBeNull();
    expect(getAuthBoundaryMessageKey(undefined)).toBeNull();
  });
});

describe("auth boundary events", () => {
  it("returns the detail without touching the window during SSR", () => {
    vi.stubGlobal("window", undefined);
    const detail = emitAuthBoundaryEvent({
      reason: "signed_out",
      preserveNextPath: true,
      nextPath: "/a",
    });
    expect(detail).toMatchObject({
      reason: "signed_out",
      preserveNextPath: true,
      redirectTo: "/login?reason=signed_out&next=%2Fa",
    });
    expect(subscribeAuthBoundaryEvents(() => {})()).toBeUndefined();
  });

  it("still returns the detail when storage writes fail", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    const detail = emitAuthBoundaryEvent({
      reason: "session_revoked",
      preserveNextPath: false,
    });
    expect(detail.reason).toBe("session_revoked");
    expect(window.localStorage.getItem(AUTH_BOUNDARY_STORAGE_KEY)).toBeNull();
  });

  it("delivers same-tab events, ignores detail-less events, and unsubscribes", () => {
    const seen: string[] = [];
    const unsubscribe = subscribeAuthBoundaryEvents((e) => seen.push(e.reason));
    emitAuthBoundaryEvent({
      reason: "session_expired",
      preserveNextPath: false,
    });
    window.dispatchEvent(new CustomEvent(AUTH_BOUNDARY_EVENT_NAME));
    expect(seen).toEqual(["session_expired"]);
    unsubscribe();
    emitAuthBoundaryEvent({ reason: "signed_out", preserveNextPath: false });
    expect(seen).toEqual(["session_expired"]);
  });

  it("accepts well-formed cross-tab events and drops malformed ones", () => {
    const seen: unknown[] = [];
    const unsubscribe = subscribeAuthBoundaryEvents((e) => seen.push(e));
    const send = (key: string | null, newValue: string | null) =>
      window.dispatchEvent(new StorageEvent("storage", { key, newValue }));

    send("other.key", "{}");
    send(AUTH_BOUNDARY_STORAGE_KEY, null);
    send(AUTH_BOUNDARY_STORAGE_KEY, "{bad");
    for (const partial of [
      { preserveNextPath: false, redirectTo: "/l", occurredAt: 1 },
      { reason: "signed_out", redirectTo: "/l", occurredAt: 1 },
      { reason: "signed_out", preserveNextPath: false, occurredAt: 1 },
      { reason: "signed_out", preserveNextPath: false, redirectTo: "/l" },
    ]) {
      send(AUTH_BOUNDARY_STORAGE_KEY, JSON.stringify(partial));
    }
    expect(seen).toEqual([]);

    send(
      AUTH_BOUNDARY_STORAGE_KEY,
      JSON.stringify({
        reason: "weird",
        preserveNextPath: true,
        redirectTo: "/login",
        occurredAt: 5,
      }),
    );
    expect(seen).toEqual([
      {
        reason: "session_invalid",
        preserveNextPath: true,
        redirectTo: "/login",
        occurredAt: 5,
      },
    ]);
    unsubscribe();
  });
});
