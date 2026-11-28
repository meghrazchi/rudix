import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const sdk = vi.hoisted(() => {
  const state = { imported: false };
  const integration = (name: string) => () => ({ name });
  return {
    state,
    module: {
      init: vi.fn(),
      addBreadcrumb: vi.fn(),
      captureException: vi.fn(),
      eventFiltersIntegration: vi.fn(integration("EventFilters")),
      functionToStringIntegration: vi.fn(integration("FunctionToString")),
      linkedErrorsIntegration: vi.fn(integration("LinkedErrors")),
      dedupeIntegration: vi.fn(integration("Dedupe")),
      globalHandlersIntegration: vi.fn(integration("GlobalHandlers")),
    },
  };
});

vi.mock("@sentry/browser", () => {
  sdk.state.imported = true;
  return sdk.module;
});

import {
  addFrontendBreadcrumb,
  captureFrontendException,
  frontendMonitoringClient,
  isFrontendMonitoringEnabled,
  resetFrontendBreadcrumbsForTesting,
} from "@/lib/observability";
import {
  buildSentryInitOptions,
  createSdkBackend,
  loadSentrySdkBackend,
  readSentrySdkConfig,
} from "@/lib/observability/sentry-sdk";

const KEYS = [
  "NEXT_PUBLIC_SENTRY_DSN",
  "NEXT_PUBLIC_SENTRY_CLIENT",
  "NEXT_PUBLIC_SENTRY_TUNNEL",
  "NEXT_PUBLIC_SENTRY_ENVIRONMENT",
  "NEXT_PUBLIC_SENTRY_RELEASE",
  "NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE",
] as const;
const original = Object.fromEntries(KEYS.map((key) => [key, process.env[key]]));

function setEnv(values: Partial<Record<(typeof KEYS)[number], string>>) {
  for (const key of KEYS) {
    if (values[key] === undefined) delete process.env[key];
    else process.env[key] = values[key];
  }
  resetFrontendBreadcrumbsForTesting();
}

type InitOptions = ReturnType<typeof buildSentryInitOptions>;

describe("Sentry SDK client (R07-11)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sdk.state.imported = false;
  });

  afterEach(() => {
    for (const key of KEYS) {
      if (original[key] === undefined) delete process.env[key];
      else process.env[key] = original[key];
    }
    resetFrontendBreadcrumbsForTesting();
    vi.unstubAllGlobals();
  });

  it("imports nothing and sends nothing without a DSN", async () => {
    setEnv({});
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);

    expect(isFrontendMonitoringEnabled()).toBe(false);
    addFrontendBreadcrumb({ category: "app", message: "start" });
    await captureFrontendException(new Error("boom"));

    expect(sdk.state.imported).toBe(false);
    expect(sdk.module.init).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(readSentrySdkConfig()).toBeNull();
    const importSdk = vi.fn();
    await expect(loadSentrySdkBackend(importSdk)).resolves.toBeNull();
    expect(importSdk).not.toHaveBeenCalled();
  });

  it("defaults to the SDK client; legacy only when asked for", () => {
    setEnv({});
    expect(frontendMonitoringClient()).toBe("sdk");
    setEnv({ NEXT_PUBLIC_SENTRY_CLIENT: "unknown" });
    expect(frontendMonitoringClient()).toBe("sdk");
    setEnv({ NEXT_PUBLIC_SENTRY_CLIENT: " Legacy " });
    expect(frontendMonitoringClient()).toBe("legacy");
  });

  it("initialises errors-only with minimal integrations and the tunnel", async () => {
    setEnv({
      NEXT_PUBLIC_SENTRY_DSN: "https://public@o1.ingest.sentry.io/42",
      NEXT_PUBLIC_SENTRY_TUNNEL: "/monitoring/sentry",
      NEXT_PUBLIC_SENTRY_ENVIRONMENT: "staging",
      NEXT_PUBLIC_SENTRY_RELEASE: "rudix@0.9.0",
      NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE: "0.25",
    });
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);

    addFrontendBreadcrumb({
      category: "api.request",
      message: "GET /chat",
      data: { question: "private question" },
    });
    await captureFrontendException(new Error("boom"), {
      feature: "chat",
      requestId: "req-1",
      tags: { status: 500, empty: null },
      extra: { endpoint: "/chat" },
    });

    expect(sdk.state.imported).toBe(true);
    expect(sdk.module.init).toHaveBeenCalledTimes(1);
    const options = sdk.module.init.mock.calls[0][0] as InitOptions;
    expect(options).toMatchObject({
      dsn: "https://public@o1.ingest.sentry.io/42",
      environment: "staging",
      release: "rudix@0.9.0",
      sampleRate: 0.25,
      tracesSampleRate: 0,
      tunnel: "/monitoring/sentry",
      defaultIntegrations: false,
      dataCollection: {
        userInfo: false,
        cookies: false,
        httpHeaders: false,
        httpBodies: [],
        urlQueryParams: false,
      },
    });
    const names = (options.integrations as Array<{ name: string }>).map(
      (entry) => entry.name,
    );
    expect(names).toEqual([
      "EventFilters",
      "FunctionToString",
      "LinkedErrors",
      "Dedupe",
      "GlobalHandlers",
    ]);
    expect(JSON.stringify(options)).not.toMatch(/replay|browserTracing/i);

    // The queued breadcrumb reaches the SDK once it is ready.
    expect(sdk.module.addBreadcrumb).toHaveBeenCalledTimes(1);
    expect(sdk.module.addBreadcrumb.mock.calls[0][0]).toMatchObject({
      category: "api.request",
      message: "GET /chat",
    });
    expect(sdk.module.captureException).toHaveBeenCalledWith(
      expect.any(Error),
      {
        level: "error",
        tags: { feature: "chat", request_id: "req-1", status: "500" },
        extra: { context: { endpoint: "/chat" } },
      },
    );
    // The SDK sends through its own transport, never the legacy fetch.
    expect(fetchSpy).not.toHaveBeenCalled();

    // Later calls reuse the initialised client.
    addFrontendBreadcrumb({ category: "app", message: "again" });
    await captureFrontendException("string error");
    expect(sdk.module.init).toHaveBeenCalledTimes(1);
    await vi.waitFor(() =>
      expect(sdk.module.addBreadcrumb).toHaveBeenCalledTimes(2),
    );
  });

  it("drops an unsafe tunnel value and clamps the sample rate", () => {
    setEnv({
      NEXT_PUBLIC_SENTRY_DSN: "https://public@o1.ingest.sentry.io/42",
      NEXT_PUBLIC_SENTRY_TUNNEL: "https://evil.example/collect",
      NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE: "7",
    });
    expect(readSentrySdkConfig()).toMatchObject({
      tunnel: undefined,
      sampleRate: 1,
      release: undefined,
    });
    setEnv({
      NEXT_PUBLIC_SENTRY_DSN: "https://public@o1.ingest.sentry.io/42",
      NEXT_PUBLIC_SENTRY_TUNNEL: "//evil.example/collect",
      NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE: "nope",
    });
    expect(readSentrySdkConfig()).toMatchObject({
      tunnel: undefined,
      sampleRate: 1,
    });
  });

  it("scrubs tokens, fragments, emails and private text before sending", () => {
    const options = buildSentryInitOptions(sdk.module as never, {
      dsn: "https://public@o1.ingest.sentry.io/42",
      environment: "test",
      release: undefined,
      sampleRate: 1,
      tunnel: undefined,
    });
    const event = options.beforeSend?.(
      {
        type: undefined,
        message:
          "Reset failed for jane@example.com at https://app.test/reset#token=abc123",
        user: { email: "jane@example.com", ip_address: "10.0.0.1" },
        request: {
          url: "https://app.test/verify-email?token=secret#frag",
          data: { password: "hunter2" },
          cookies: { session: "s" },
          headers: { Authorization: "Bearer abc" },
          query_string: "token=secret",
        },
        exception: {
          values: [
            {
              type: "Error",
              value: "Bearer eyJhbGciOi.eyJzdWIiOi.sig failed",
              stacktrace: {
                frames: [
                  {
                    filename: "https://app.test/_next/static/a.js?v=1#x",
                    abs_path: "https://app.test/chat?q=private",
                    vars: { prompt: "secret prompt" },
                  },
                ],
              },
            },
          ],
        },
        breadcrumbs: [
          { category: "console", message: "console output" },
          {
            category: "navigation",
            data: { to: "/reset-password#token=abc", from: "/login" },
          },
        ],
        extra: {
          context: {
            question: "private question",
            prompt: "p",
            endpoint: "/x",
          },
          document_text: "confidential",
        },
      },
      {},
    ) as unknown as Record<string, unknown>;

    const serialised = JSON.stringify(event);
    for (const secret of [
      "jane@example.com",
      "abc123",
      "token=secret",
      "hunter2",
      "Bearer abc",
      "eyJhbGciOi",
      "v=1",
      "q=private",
      "secret prompt",
      "private question",
      "confidential",
      "console output",
      "10.0.0.1",
    ]) {
      expect(serialised).not.toContain(secret);
    }
    expect(event.user).toBeUndefined();
    expect(event.request).toEqual({ url: "https://app.test/verify-email" });
    expect(event.message).toBe(
      "Reset failed for [email] at https://app.test/reset",
    );
    expect(event.breadcrumbs).toEqual([
      {
        category: "navigation",
        data: { to: "/reset-password", from: "/login" },
      },
    ]);
    expect((event.extra as Record<string, unknown>).context).toEqual({
      question: "[REDACTED]",
      prompt: "[REDACTED]",
      endpoint: "/x",
    });

    expect(
      options.beforeBreadcrumb?.({
        category: "fetch",
        message: "GET https://api.test/docs?token=t",
        data: { url: "https://api.test/docs?token=t", input: "chat text" },
      }),
    ).toEqual({
      category: "fetch",
      message: "GET https://api.test/docs",
      data: { url: "https://api.test/docs", input: "[REDACTED]" },
    });
    expect(options.beforeBreadcrumb?.({ category: "ui.click" })).toBeNull();
  });

  it("maps breadcrumbs and contexts onto the SDK API", async () => {
    const backend = createSdkBackend(sdk.module);
    backend.addBreadcrumb({
      category: "c",
      message: "m",
      level: "warning",
      timestamp: 2_000,
    });
    expect(sdk.module.addBreadcrumb).toHaveBeenCalledWith({
      category: "c",
      message: "m",
      level: "warning",
      data: undefined,
      timestamp: 2,
    });
    await backend.captureException(new Error("x"), {
      route: "/chat",
      traceId: "t-1",
      level: "warning",
    });
    expect(sdk.module.captureException).toHaveBeenLastCalledWith(
      expect.any(Error),
      {
        level: "warning",
        tags: { route: "/chat", trace_id: "t-1" },
        extra: undefined,
      },
    );
  });

  it("legacy client: no SDK import, envelope to the DSN host", async () => {
    setEnv({
      NEXT_PUBLIC_SENTRY_CLIENT: "legacy",
      NEXT_PUBLIC_SENTRY_DSN: "https://public@sentry.example.com/42",
      NEXT_PUBLIC_SENTRY_TUNNEL: "/monitoring/sentry",
    });
    const fetchSpy = vi
      .fn()
      .mockResolvedValue(new Response(null, { status: 200 }));
    vi.stubGlobal("fetch", fetchSpy);

    await captureFrontendException(new Error("legacy"));

    expect(sdk.module.init).not.toHaveBeenCalled();
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(String(fetchSpy.mock.calls[0][0])).toContain(
      "https://sentry.example.com/api/42/envelope/",
    );
  });

  it("legacy client with an unusable DSN stays silent", async () => {
    setEnv({
      NEXT_PUBLIC_SENTRY_CLIENT: "legacy",
      NEXT_PUBLIC_SENTRY_DSN: "not a dsn",
    });
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    addFrontendBreadcrumb({ category: "c", message: "m" });
    await captureFrontendException(new Error("legacy"));
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("a failing SDK import never throws into the app", async () => {
    setEnv({ NEXT_PUBLIC_SENTRY_DSN: "https://public@o1.ingest.sentry.io/42" });
    sdk.module.init.mockImplementationOnce(() => {
      throw new Error("init failed");
    });
    await expect(
      captureFrontendException(new Error("boom")),
    ).resolves.toBeUndefined();
    addFrontendBreadcrumb({ category: "c", message: "m" });
    expect(sdk.module.captureException).not.toHaveBeenCalled();
  });
});
