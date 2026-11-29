import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const observability = vi.hoisted(() => ({
  addFrontendBreadcrumb: vi.fn(),
  captureFrontendException: vi.fn(),
}));
vi.mock("@/lib/observability", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/observability")>()),
  addFrontendBreadcrumb: observability.addFrontendBreadcrumb,
  captureFrontendException: observability.captureFrontendException,
}));

import {
  AUTH_BOUNDARY_EVENT_NAME,
  clearSessionStorage,
  readSessionFromStorage,
  writeSessionToStorage,
  type AuthBoundaryEventDetail,
  type AuthenticatedSession,
} from "@/lib/auth-session";
import { clearCrossTabRefreshLease } from "@/lib/auth-refresh-coordinator";
import {
  apiRequest,
  apiRequestVoid,
  clearFrontendAuthState,
  currentStepUpToken,
  getJwtExpirationTimeMs,
  performLogout,
  refreshAccessToken,
  runWithStepUpToken,
  STEP_UP_HEADER,
  syncSessionRefreshState,
} from "@/lib/api/request";

const API = "http://api.test";
const REFRESH_URL = "http://api.test/auth/refresh";

function json(
  body: unknown,
  status = 200,
  headers: HeadersInit = {},
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function b64url(value: unknown): string {
  return btoa(typeof value === "string" ? value : JSON.stringify(value))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

function jwt(payload: unknown): string {
  return `${b64url({ alg: "HS256" })}.${b64url(payload as object)}.sig`;
}

function jwtExpiringIn(seconds: number): string {
  return jwt({ sub: "u", exp: Math.floor(Date.now() / 1000) + seconds });
}

function session(
  overrides: Partial<AuthenticatedSession> = {},
): AuthenticatedSession {
  return {
    userId: "user-1",
    email: "u@example.com",
    role: "member",
    organizationId: "11111111-1111-4111-8111-111111111111",
    organizationName: "Org",
    accessToken: jwtExpiringIn(3600),
    ...overrides,
  };
}

const fetchMock = vi.fn<typeof fetch>();
const originalEnv = { ...process.env };
let boundaryReasons: string[] = [];
const onBoundary = (event: Event) => {
  boundaryReasons.push(
    (event as CustomEvent<AuthBoundaryEventDetail>).detail.reason,
  );
};

beforeEach(() => {
  fetchMock.mockReset();
  observability.addFrontendBreadcrumb.mockReset();
  observability.captureFrontendException.mockReset();
  window.localStorage.clear();
  clearSessionStorage();
  clearCrossTabRefreshLease();
  vi.stubGlobal("fetch", fetchMock);
  process.env = { ...originalEnv };
  process.env.NEXT_PUBLIC_AUTH_PROVIDER = "clerk";
  boundaryReasons = [];
  window.addEventListener(AUTH_BOUNDARY_EVENT_NAME, onBoundary);
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.removeEventListener(AUTH_BOUNDARY_EVENT_NAME, onBoundary);
  syncSessionRefreshState(null);
  vi.useRealTimers();
  vi.unstubAllEnvs();
  clearSessionStorage();
  clearCrossTabRefreshLease();
  process.env = { ...originalEnv };
});

function lastInit(): RequestInit {
  return fetchMock.mock.calls.at(-1)?.[1] as RequestInit;
}

function lastUrl(): string {
  return String(fetchMock.mock.calls.at(-1)?.[0]);
}

describe("request building", () => {
  it("normalizes relative paths, base URL slashes and query arrays", async () => {
    fetchMock.mockResolvedValueOnce(json({ ok: true }));
    await apiRequest("health", {
      apiBaseUrl: `${API}/`,
      retry: false,
      query: { a: [1, null, undefined, "x"], b: null, c: undefined, d: false },
    });
    expect(lastUrl()).toBe(`${API}/health?a=1&a=x&d=false`);
  });

  it("passes absolute URLs through and ignores blank explicit tokens", async () => {
    writeSessionToStorage(session({ accessToken: "   " }));
    fetchMock.mockResolvedValueOnce(json({}));
    await apiRequest("https://other.test/x", { token: "  ", retry: false });
    expect(lastUrl()).toBe("https://other.test/x");
    expect(new Headers(lastInit().headers).has("Authorization")).toBe(false);
  });

  it("keeps caller supplied Accept and X-Request-ID headers", async () => {
    fetchMock.mockResolvedValueOnce(json({}));
    await apiRequest("/x", {
      apiBaseUrl: API,
      retry: false,
      headers: { Accept: "text/plain", "X-Request-ID": "mine" },
    });
    const headers = new Headers(lastInit().headers);
    expect(headers.get("Accept")).toBe("text/plain");
    expect(headers.get("X-Request-ID")).toBe("mine");
  });

  it("sends no request id when crypto.randomUUID is unavailable", async () => {
    vi.stubGlobal("crypto", {});
    fetchMock.mockResolvedValueOnce(json({}));
    await apiRequest("/x", { apiBaseUrl: API, retry: false });
    expect(new Headers(lastInit().headers).has("X-Request-ID")).toBe(false);
  });

  it("sets the JSON content type and drops it for GET", async () => {
    fetchMock.mockImplementation(async () => json({}));
    await apiRequest("/x", {
      apiBaseUrl: API,
      method: "POST",
      json: { a: 1 },
      retry: false,
    });
    expect(new Headers(lastInit().headers).get("Content-Type")).toBe(
      "application/json",
    );
    expect(lastInit().body).toBe('{"a":1}');
    await apiRequest("/x", {
      apiBaseUrl: API,
      json: { a: 1 },
      headers: { "Content-Type": "text/plain" },
      retry: false,
    });
    expect(new Headers(lastInit().headers).has("Content-Type")).toBe(false);
  });

  it("carries the step-up token only for the request started inside the scope", async () => {
    fetchMock.mockImplementation(async () => json({}));
    expect(currentStepUpToken()).toBeNull();
    await runWithStepUpToken("step", () =>
      apiRequest("/x", { apiBaseUrl: API, retry: false }),
    );
    expect(new Headers(lastInit().headers).get(STEP_UP_HEADER)).toBe("step");
    expect(currentStepUpToken()).toBeNull();
    await apiRequest("/x", { apiBaseUrl: API, retry: false });
    expect(new Headers(lastInit().headers).has(STEP_UP_HEADER)).toBe(false);
  });
});

describe("response handling", () => {
  it("returns blob, text, parsed JSON, raw text and empty bodies", async () => {
    fetchMock.mockResolvedValueOnce(new Response("blobby"));
    const blob = await apiRequest<Blob>("/x", {
      apiBaseUrl: API,
      responseType: "blob",
      retry: false,
    });
    expect(await blob.text()).toBe("blobby");
    fetchMock.mockResolvedValueOnce(new Response("plain"));
    expect(
      await apiRequest<string>("/x", {
        apiBaseUrl: API,
        responseType: "text",
        retry: false,
      }),
    ).toBe("plain");
    fetchMock.mockResolvedValueOnce(new Response("not json"));
    expect(await apiRequest("/x", { apiBaseUrl: API, retry: false })).toBe(
      "not json",
    );
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    expect(await apiRequest("/x", { apiBaseUrl: API, retry: false })).toEqual(
      {},
    );
  });

  it("apiRequestVoid resolves to undefined", async () => {
    fetchMock.mockResolvedValueOnce(json({ a: 1 }));
    expect(
      await apiRequestVoid("/x", { apiBaseUrl: API, retry: false }),
    ).toBeUndefined();
  });

  it("survives unparsable base URLs when computing the log pathname", async () => {
    fetchMock.mockResolvedValueOnce(json({ ok: 1 }));
    expect(
      await apiRequest("/x", { apiBaseUrl: "not a url", retry: false }),
    ).toEqual({ ok: 1 });
    expect(lastUrl()).toBe("not a url/x");
  });

  it("records breadcrumbs for known user actions", async () => {
    fetchMock.mockImplementation(async () => json({}));
    const actions: Array<[string, string, string, string]> = [
      [
        "POST",
        "/documents/upload",
        "documents.lifecycle",
        "Document upload started",
      ],
      [
        "DELETE",
        "/documents/d1",
        "documents.lifecycle",
        "Document delete requested",
      ],
      [
        "POST",
        "/documents/d1/reindex",
        "documents.lifecycle",
        "Document re-index requested",
      ],
      ["POST", "/chat", "chat.query", "Chat question submitted"],
      [
        "POST",
        "/evaluations/run",
        "evaluations.run",
        "Evaluation run requested",
      ],
      [
        "GET",
        "/pipeline/runs/resolve",
        "pipeline.graph",
        "Pipeline graph load requested",
      ],
      [
        "GET",
        "/pipeline/runs/r1",
        "pipeline.graph",
        "Pipeline graph load requested",
      ],
      ["GET", "/admin/things", "admin.view", "Admin data requested"],
    ];
    for (const [method, path, category, message] of actions) {
      observability.addFrontendBreadcrumb.mockClear();
      await apiRequest(path, {
        apiBaseUrl: API,
        method: method as "GET",
        retry: false,
      });
      expect(observability.addFrontendBreadcrumb).toHaveBeenCalledWith(
        expect.objectContaining({ category, message, level: "info" }),
      );
    }
    observability.addFrontendBreadcrumb.mockClear();
    await apiRequest("/other", { apiBaseUrl: API, retry: false });
    expect(observability.addFrontendBreadcrumb).not.toHaveBeenCalled();
  });

  it("captures failures with request ids and does not retry unsafe methods", async () => {
    fetchMock.mockResolvedValueOnce(
      json({ detail: { code: "boom", message: "bad" } }, 500, {
        "x-request-id": "req-9",
      }),
    );
    await expect(
      apiRequest("/x", { apiBaseUrl: API, method: "POST" }),
    ).rejects.toMatchObject({ status: 500, requestId: "req-9" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(observability.addFrontendBreadcrumb).toHaveBeenCalledWith(
      expect.objectContaining({
        category: "api.error",
        message: "POST /x failed",
        level: "warning",
      }),
    );
    expect(observability.captureFrontendException).toHaveBeenCalledTimes(1);
  });
});

describe("retries", () => {
  it("retries safe requests on retryable statuses with zero delay", async () => {
    fetchMock
      .mockResolvedValueOnce(json({ detail: "busy" }, 503))
      .mockResolvedValueOnce(json({ ok: true }));
    expect(
      await apiRequest("/x", {
        apiBaseUrl: API,
        retry: { maxRetries: 1, baseDelayMs: 0 },
      }),
    ).toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("does not retry non-retryable statuses or exhausted budgets", async () => {
    fetchMock.mockImplementation(async () => json({ detail: "nope" }, 404));
    await expect(
      apiRequest("/x", {
        apiBaseUrl: API,
        retry: { maxRetries: 3, baseDelayMs: 0 },
      }),
    ).rejects.toMatchObject({ status: 404 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => json({ detail: "busy" }, 503));
    await expect(
      apiRequest("/x", {
        apiBaseUrl: API,
        retry: { maxRetries: 1, baseDelayMs: 0 },
      }),
    ).rejects.toMatchObject({ status: 503 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("uses custom retryable status codes", async () => {
    fetchMock
      .mockResolvedValueOnce(json({ detail: "x" }, 429))
      .mockResolvedValueOnce(json({ ok: 1 }));
    await apiRequest("/x", {
      apiBaseUrl: API,
      retry: { maxRetries: 1, baseDelayMs: 0, retryableStatusCodes: [429] },
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => json({ detail: "busy" }, 503));
    await expect(
      apiRequest("/x", {
        apiBaseUrl: API,
        retry: { maxRetries: 2, baseDelayMs: 0, retryableStatusCodes: [429] },
      }),
    ).rejects.toMatchObject({ status: 503 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("only retries network failures when status 0 is listed as retryable", async () => {
    fetchMock.mockRejectedValue(new TypeError("offline"));
    await expect(
      apiRequest("/x", {
        apiBaseUrl: API,
        retry: { maxRetries: 2, baseDelayMs: 0 },
      }),
    ).rejects.toMatchObject({ code: "network_error", status: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fetchMock.mockReset();
    fetchMock
      .mockRejectedValueOnce(new TypeError("offline"))
      .mockResolvedValueOnce(json({ ok: true }));
    expect(
      await apiRequest("/x", {
        apiBaseUrl: API,
        retry: { maxRetries: 1, baseDelayMs: 0, retryableStatusCodes: [0] },
      }),
    ).toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    fetchMock.mockReset();
    fetchMock.mockRejectedValue(new TypeError("offline"));
    await expect(
      apiRequest("/x", {
        apiBaseUrl: API,
        method: "POST",
        retry: { maxRetries: 2, baseDelayMs: 0, retryableStatusCodes: [0] },
      }),
    ).rejects.toMatchObject({ code: "network_error", status: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("waits for the backoff delay before retrying", async () => {
    fetchMock
      .mockResolvedValueOnce(json({ detail: "busy" }, 503))
      .mockResolvedValueOnce(json({ ok: true }));
    expect(
      await apiRequest("/x", {
        apiBaseUrl: API,
        retry: { maxRetries: 1, baseDelayMs: 5 },
      }),
    ).toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("falls back to the safe retry env default", async () => {
    process.env.NEXT_PUBLIC_API_SAFE_RETRIES = "0";
    fetchMock.mockImplementation(async () => json({ detail: "busy" }, 503));
    await expect(apiRequest("/x", { apiBaseUrl: API })).rejects.toMatchObject({
      status: 503,
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("aborting", () => {
  it("forwards an already aborted external signal", async () => {
    const external = new AbortController();
    external.abort("gone");
    fetchMock.mockImplementation(async (_url, init) => {
      if (init?.signal?.aborted)
        throw new DOMException("aborted", "AbortError");
      return json({});
    });
    await expect(
      apiRequest("/x", {
        apiBaseUrl: API,
        retry: false,
        signal: external.signal,
      }),
    ).rejects.toMatchObject({ code: "network_error" });
    expect(lastInit().signal?.aborted).toBe(true);
  });

  it("propagates later aborts of the external signal", async () => {
    const external = new AbortController();
    let seen: AbortSignal | undefined;
    fetchMock.mockImplementation(async (_url, init) => {
      seen = init?.signal ?? undefined;
      external.abort("later");
      return json({});
    });
    await apiRequest("/x", {
      apiBaseUrl: API,
      retry: false,
      signal: external.signal,
    });
    expect(seen?.aborted).toBe(true);
  });
});

describe("JWT expiry parsing", () => {
  it("returns null for malformed tokens and invalid exp claims", () => {
    expect(getJwtExpirationTimeMs(null)).toBeNull();
    expect(getJwtExpirationTimeMs("  ")).toBeNull();
    expect(getJwtExpirationTimeMs("a.b")).toBeNull();
    expect(getJwtExpirationTimeMs("a..c")).toBeNull();
    expect(getJwtExpirationTimeMs("a.%%%.c")).toBeNull();
    expect(getJwtExpirationTimeMs(`h.${b64url("[1]")}.s`)).toBeNull();
    expect(getJwtExpirationTimeMs(`h.${b64url("null")}.s`)).toBeNull();
    expect(getJwtExpirationTimeMs(jwt({ exp: "soon" }))).toBeNull();
    expect(getJwtExpirationTimeMs(jwt({ exp: 0 }))).toBeNull();
    expect(getJwtExpirationTimeMs(jwt({ exp: -5 }))).toBeNull();
    expect(getJwtExpirationTimeMs(jwt({ exp: 100 }))).toBe(100_000);
  });

  it("decodes through Buffer when atob is missing and fails without both", () => {
    const token = jwt({ exp: 200 });
    vi.stubGlobal("atob", undefined);
    expect(getJwtExpirationTimeMs(token)).toBe(200_000);
    vi.stubGlobal("Buffer", undefined);
    expect(getJwtExpirationTimeMs(token)).toBeNull();
  });
});

describe("token refresh", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_AUTH_REFRESH_URL = REFRESH_URL;
  });

  it("returns the stored session when refresh is not configured", async () => {
    delete process.env.NEXT_PUBLIC_AUTH_REFRESH_URL;
    const s = session();
    writeSessionToStorage(s);
    expect(await refreshAccessToken()).toEqual(s);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("returns null without a session for non-startup triggers", async () => {
    expect(await refreshAccessToken({ trigger: "401" })).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("skips startup refresh when the token has no expiry", async () => {
    const s = session({ accessToken: "opaque" });
    writeSessionToStorage(s);
    expect(await refreshAccessToken({ trigger: "startup" })).toEqual(s);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("skips startup refresh for sessions without any access token", async () => {
    const s = session({ accessToken: null });
    writeSessionToStorage(s);
    expect(await refreshAccessToken({ trigger: "startup" })).toEqual(
      readSessionFromStorage(),
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("skips preflight refresh when the token is not near expiry", async () => {
    const s = session();
    writeSessionToStorage(s);
    expect(await refreshAccessToken()).toEqual(s);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refreshes near expiry and merges the response into the session", async () => {
    writeSessionToStorage(session({ accessToken: jwtExpiringIn(10) }));
    fetchMock.mockResolvedValueOnce(
      json({
        token: "new-token",
        userId: "user-2",
        email: "n@example.com",
        role: "ADMIN",
        organizationId: "org-2",
        organizationName: "Org Two",
      }),
    );
    const refreshed = await refreshAccessToken();
    expect(refreshed).toEqual({
      userId: "user-2",
      email: "n@example.com",
      role: "admin",
      organizationId: "org-2",
      organizationName: "Org Two",
      accessToken: "new-token",
    });
    expect(lastUrl()).toBe(REFRESH_URL);
    expect(lastInit()).toMatchObject({
      method: "POST",
      credentials: "include",
      cache: "no-store",
    });
    expect(readSessionFromStorage()?.accessToken).toBe("new-token");
  });

  it("keeps current session fields the response omits", async () => {
    writeSessionToStorage(session({ accessToken: jwtExpiringIn(10) }));
    fetchMock.mockResolvedValueOnce(json({ access_token: "tok2" }));
    expect(await refreshAccessToken()).toMatchObject({
      userId: "user-1",
      email: "u@example.com",
      role: "member",
      organizationName: "Org",
      accessToken: "tok2",
    });
  });

  it("shares one in-flight refresh between concurrent callers", async () => {
    writeSessionToStorage(session({ accessToken: jwtExpiringIn(10) }));
    fetchMock.mockImplementation(async () => json({ access_token: "shared" }));
    const [a, b] = await Promise.all([
      refreshAccessToken(),
      refreshAccessToken(),
    ]);
    expect(a?.accessToken).toBe("shared");
    expect(b?.accessToken).toBe("shared");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("rejects responses without a token and non-object bodies", async () => {
    writeSessionToStorage(session({ accessToken: jwtExpiringIn(10) }));
    fetchMock.mockResolvedValueOnce(json("just a string"));
    await expect(refreshAccessToken()).rejects.toMatchObject({ status: 401 });
    fetchMock.mockResolvedValueOnce(json({ user_id: "x" }));
    await expect(refreshAccessToken()).rejects.toMatchObject({
      status: 401,
      code: "session_invalid",
    });
  });

  it("restores a signed-out tab to null on 401 or 403 and fills defaults", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "no cookie" }, 401));
    expect(await refreshAccessToken({ trigger: "startup" })).toBeNull();
    fetchMock.mockResolvedValueOnce(json({ detail: "forbidden" }, 403));
    expect(await refreshAccessToken({ trigger: "startup" })).toBeNull();
    fetchMock.mockResolvedValueOnce(json({ detail: "boom" }, 500));
    await expect(
      refreshAccessToken({ trigger: "startup" }),
    ).rejects.toMatchObject({
      status: 500,
    });
    fetchMock.mockResolvedValueOnce(json({ access_token: "restored" }));
    expect(await refreshAccessToken({ trigger: "startup" })).toEqual({
      userId: "unknown-user",
      email: null,
      role: "member",
      organizationId: null,
      organizationName: null,
      accessToken: "restored",
    });
  });

  it("deduplicates concurrent startup restores", async () => {
    fetchMock.mockImplementation(async () =>
      json({ access_token: "once", user_id: "u9" }),
    );
    const [a, b] = await Promise.all([
      refreshAccessToken({ trigger: "startup" }),
      refreshAccessToken({ trigger: "startup" }),
    ]);
    expect(a?.userId).toBe("u9");
    expect(b?.userId).toBe("u9");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("honours the configured refresh skew and ignores invalid values", async () => {
    const run = async (skew: string | undefined, secondsLeft: number) => {
      fetchMock.mockReset();
      fetchMock.mockImplementation(async () => json({ access_token: "r" }));
      if (skew === undefined)
        delete process.env.NEXT_PUBLIC_AUTH_REFRESH_SKEW_SECONDS;
      else process.env.NEXT_PUBLIC_AUTH_REFRESH_SKEW_SECONDS = skew;
      writeSessionToStorage(
        session({ accessToken: jwtExpiringIn(secondsLeft) }),
      );
      await refreshAccessToken();
      return fetchMock.mock.calls.length;
    };
    expect(await run("10", 30)).toBe(0);
    expect(await run("abc", 30)).toBe(1);
    expect(await run("", 30)).toBe(1);
    expect(await run("-5", 30)).toBe(0);
  });

  it("falls back to the default refresh path when the env disappears mid-flight", async () => {
    writeSessionToStorage(session({ accessToken: jwtExpiringIn(10) }));
    let reads = 0;
    Object.defineProperty(process.env, "NEXT_PUBLIC_AUTH_REFRESH_URL", {
      configurable: true,
      get: () => (reads++ === 0 ? REFRESH_URL : undefined),
    });
    fetchMock.mockResolvedValueOnce(json({ access_token: "via-default" }));
    await refreshAccessToken();
    expect(lastUrl()).toBe("http://localhost:8000/api/v1/auth/token/refresh");
  });
});

describe("401 handling and boundary reasons", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_AUTH_REFRESH_URL = REFRESH_URL;
  });

  it.each([
    [401, "session_expired"],
    [403, "session_revoked"],
    [400, "session_invalid"],
    [422, "session_invalid"],
    [500, "session_refresh_failed"],
  ])("maps a %s refresh failure to %s", async (status, reason) => {
    writeSessionToStorage(session({ accessToken: jwtExpiringIn(5) }));
    fetchMock.mockResolvedValueOnce(json({ detail: "x" }, status));
    await expect(
      apiRequest("/x", { apiBaseUrl: API, retry: false }),
    ).rejects.toMatchObject({ status });
    expect(boundaryReasons).toEqual([reason]);
    expect(readSessionFromStorage()).toBeNull();
  });

  it("uses the generic reason for non-API refresh errors", async () => {
    writeSessionToStorage(session({ accessToken: jwtExpiringIn(5) }));
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    await expect(
      apiRequest("/x", { apiBaseUrl: API, retry: false }),
    ).rejects.toThrow();
    expect(boundaryReasons).toEqual(["session_refresh_failed"]);
  });

  it("replays unsafe requests after a 401 refresh with authRetry always", async () => {
    writeSessionToStorage(session());
    fetchMock
      .mockResolvedValueOnce(json({ detail: "expired" }, 401))
      .mockResolvedValueOnce(json({ access_token: "fresh" }))
      .mockResolvedValueOnce(json({ done: true }));
    expect(
      await apiRequest("/x", {
        apiBaseUrl: API,
        method: "POST",
        authRetry: "always",
        retry: false,
      }),
    ).toEqual({ done: true });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(new Headers(lastInit().headers).get("Authorization")).toBe(
      "Bearer fresh",
    );
  });

  it("refreshes but does not replay with authRetry never, even for GET", async () => {
    writeSessionToStorage(session());
    fetchMock
      .mockResolvedValueOnce(json({ detail: "expired" }, 401))
      .mockResolvedValueOnce(json({ access_token: "fresh" }));
    await expect(
      apiRequest("/x", { apiBaseUrl: API, authRetry: "never", retry: false }),
    ).rejects.toMatchObject({
      status: 401,
      code: "session_refresh_required_retry",
      retryable: true,
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(readSessionFromStorage()?.accessToken).toBe("fresh");
  });

  it("signs out when the 401 refresh itself fails", async () => {
    writeSessionToStorage(session());
    fetchMock
      .mockResolvedValueOnce(json({ detail: "expired" }, 401))
      .mockResolvedValueOnce(json({ detail: "revoked" }, 403));
    await expect(
      apiRequest("/x", { apiBaseUrl: API, retry: false }),
    ).rejects.toMatchObject({ status: 403 });
    expect(boundaryReasons).toEqual(["session_revoked"]);
    expect(readSessionFromStorage()).toBeNull();
  });

  it("signs out on a second 401 after one replay", async () => {
    writeSessionToStorage(session());
    fetchMock
      .mockResolvedValueOnce(json({ detail: "expired" }, 401))
      .mockResolvedValueOnce(json({ access_token: "fresh" }))
      .mockResolvedValueOnce(json({ detail: "still no" }, 401));
    await expect(
      apiRequest("/x", { apiBaseUrl: API, retry: false }),
    ).rejects.toMatchObject({ status: 401 });
    expect(boundaryReasons).toEqual(["session_expired"]);
  });

  it("skips auth refresh handling when skipAuthRefresh is set", async () => {
    writeSessionToStorage(session());
    fetchMock.mockResolvedValueOnce(json({ detail: "expired" }, 401));
    await expect(
      apiRequest("/x", {
        apiBaseUrl: API,
        retry: false,
        skipAuthRefresh: true,
      }),
    ).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(boundaryReasons).toEqual([]);
    expect(readSessionFromStorage()).not.toBeNull();
  });
});

describe("sign-out", () => {
  it("posts to the configured logout URL and clears local state", async () => {
    process.env.NEXT_PUBLIC_AUTH_LOGOUT_URL = "/custom/logout";
    writeSessionToStorage(session());
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await performLogout({ apiBaseUrl: API });
    expect(lastUrl()).toBe(`${API}/custom/logout`);
    expect(lastInit()).toMatchObject({
      method: "POST",
      credentials: "include",
    });
    expect(readSessionFromStorage()).toBeNull();
    expect(boundaryReasons).toEqual(["signed_out"]);
  });

  it("uses the default logout path for app auth and tolerates failures", async () => {
    process.env.NEXT_PUBLIC_AUTH_PROVIDER = "app";
    writeSessionToStorage(session());
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    await performLogout({ apiBaseUrl: API });
    expect(lastUrl()).toBe(`${API}/auth/logout`);
    expect(readSessionFromStorage()).toBeNull();
    expect(boundaryReasons).toEqual(["signed_out"]);
  });

  it("only clears local state when no logout URL applies", async () => {
    writeSessionToStorage(session());
    await performLogout();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(readSessionFromStorage()).toBeNull();
  });

  it("redirects to login outside the test environment", async () => {
    vi.stubEnv("NODE_ENV", "development");
    const replace = vi.fn();
    vi.stubGlobal("location", {
      pathname: "/documents",
      search: "?q=1",
      replace,
    });
    await clearFrontendAuthState({
      reason: "session_expired",
      preserveNextPath: true,
      redirectToLogin: true,
    });
    expect(replace).toHaveBeenCalledTimes(1);
    expect(String(replace.mock.calls[0][0])).toContain("/login");
  });

  it("does not redirect when already on the login page", async () => {
    vi.stubEnv("NODE_ENV", "development");
    const replace = vi.fn();
    vi.stubGlobal("location", { pathname: "/login", search: "", replace });
    await clearFrontendAuthState({
      reason: "session_expired",
      preserveNextPath: true,
      redirectToLogin: true,
    });
    expect(replace).not.toHaveBeenCalled();
  });

  it("works without a window (server rendering)", async () => {
    vi.stubGlobal("window", undefined);
    await expect(
      clearFrontendAuthState({
        reason: "signed_out",
        preserveNextPath: false,
        redirectToLogin: true,
      }),
    ).resolves.toBeUndefined();
  });
});

describe("proactive refresh timer", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_AUTH_REFRESH_URL = REFRESH_URL;
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  });

  it("refreshes shortly before expiry for the same session", async () => {
    const s = session({ accessToken: jwtExpiringIn(90) });
    writeSessionToStorage(s);
    fetchMock.mockImplementation(async () =>
      json({ access_token: "proactive" }),
    );
    syncSessionRefreshState(s);
    await vi.advanceTimersByTimeAsync(29_000);
    expect(fetchMock).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(readSessionFromStorage()?.accessToken).toBe("proactive");
  });

  it("does not refresh when the stored session changed or is gone", async () => {
    const s = session({ accessToken: jwtExpiringIn(90) });
    writeSessionToStorage(s);
    syncSessionRefreshState(s);
    writeSessionToStorage(session({ accessToken: jwtExpiringIn(5000) }));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetchMock).not.toHaveBeenCalled();
    syncSessionRefreshState(s);
    clearSessionStorage();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("signs out when the proactive refresh fails", async () => {
    const s = session({ accessToken: jwtExpiringIn(90) });
    writeSessionToStorage(s);
    fetchMock.mockImplementation(async () => json({ detail: "revoked" }, 403));
    syncSessionRefreshState(s);
    await vi.advanceTimersByTimeAsync(31_000);
    expect(boundaryReasons).toEqual(["session_revoked"]);
    expect(readSessionFromStorage()).toBeNull();
  });

  it("cancels a pending timer when the session is cleared", async () => {
    const s = session({ accessToken: jwtExpiringIn(90) });
    writeSessionToStorage(s);
    syncSessionRefreshState(s);
    syncSessionRefreshState(null);
    await vi.advanceTimersByTimeAsync(120_000);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not schedule for sessions that cannot be refreshed", async () => {
    syncSessionRefreshState(session({ accessToken: null }));
    syncSessionRefreshState(session({ accessToken: "opaque" }));
    delete process.env.NEXT_PUBLIC_AUTH_REFRESH_URL;
    syncSessionRefreshState(session({ accessToken: jwtExpiringIn(90) }));
    await vi.advanceTimersByTimeAsync(120_000);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
