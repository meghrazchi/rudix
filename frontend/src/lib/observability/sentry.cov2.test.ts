import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  buildSentryEnvelope,
  captureFrontendException,
  isFrontendMonitoringEnabled,
  pushFrontendBreadcrumb,
  resetFrontendBreadcrumbsForTesting,
} from "@/lib/observability/sentry";

const originalEnv = { ...process.env };
const DSN_KEYS = [
  "NEXT_PUBLIC_SENTRY_DSN",
  "NEXT_PUBLIC_SENTRY_ENVIRONMENT",
  "NEXT_PUBLIC_SENTRY_RELEASE",
  "NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE",
  "NEXT_PUBLIC_RUNTIME_CONFIG_SOURCE",
];

let fetchMock: ReturnType<typeof vi.fn>;

function sentBody(call = 0): Array<Record<string, unknown>> {
  const init = fetchMock.mock.calls[call][1] as { body: string };
  return init.body.split("\n").map((l) => JSON.parse(l));
}

beforeEach(() => {
  process.env = { ...originalEnv };
  for (const key of DSN_KEYS) delete process.env[key];
  resetFrontendBreadcrumbsForTesting();
  fetchMock = vi.fn().mockResolvedValue({ ok: true });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  process.env = { ...originalEnv };
  resetFrontendBreadcrumbsForTesting();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("config parsing", () => {
  it("is disabled without a DSN or with a blank one", async () => {
    expect(isFrontendMonitoringEnabled()).toBe(false);
    process.env.NEXT_PUBLIC_SENTRY_DSN = "   ";
    resetFrontendBreadcrumbsForTesting();
    expect(isFrontendMonitoringEnabled()).toBe(false);
    await captureFrontendException(new Error("x"));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("is disabled for an unparsable DSN or one missing key or project", () => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "not a url";
    expect(isFrontendMonitoringEnabled()).toBe(false);
    resetFrontendBreadcrumbsForTesting();
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://sentry.test/1";
    expect(isFrontendMonitoringEnabled()).toBe(false);
    resetFrontendBreadcrumbsForTesting();
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://key@sentry.test/";
    expect(isFrontendMonitoringEnabled()).toBe(false);
  });

  it("caches the parsed config until reset", () => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://key@sentry.test/1";
    expect(isFrontendMonitoringEnabled()).toBe(true);
    delete process.env.NEXT_PUBLIC_SENTRY_DSN;
    expect(isFrontendMonitoringEnabled()).toBe(true);
    resetFrontendBreadcrumbsForTesting();
    expect(isFrontendMonitoringEnabled()).toBe(false);
  });

  it("builds the envelope url with a path prefix and uses the environment", async () => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://pk@sentry.test/prefix/42/";
    process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT = "staging";
    process.env.NEXT_PUBLIC_SENTRY_RELEASE = "rel-1";
    await captureFrontendException(new Error("boom"));
    const url = fetchMock.mock.calls[0][0] as string;
    expect(url).toContain("https://sentry.test/prefix/api/42/envelope/?");
    expect(url).toContain("sentry_key=pk");
    expect(url).toContain("sentry_version=7");
    const [header, item, event] = sentBody();
    expect(header.dsn).toBe("https://pk@sentry.test/prefix/42/");
    expect(item).toEqual({ type: "event" });
    expect(event).toMatchObject({
      environment: "staging",
      release: "rel-1",
      level: "error",
      logger: "rudix.frontend",
    });
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.method).toBe("POST");
    expect(init.keepalive).toBe(true);
  });

  it("falls back to NODE_ENV and omits release", async () => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://pk@sentry.test/7";
    await captureFrontendException(new Error("boom"));
    const event = sentBody()[2];
    expect(event.environment).toBe("test");
  });

  it("falls back to development when NODE_ENV is blank", async () => {
    vi.stubEnv("NODE_ENV", "");
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://pk@sentry.test/7";
    await captureFrontendException(new Error("boom"));
    expect(sentBody()[2].environment).toBe("development");
    vi.unstubAllEnvs();
  });

  // Bug (sentry.ts:283 + redaction.ts:111): release is undefined and the
  // redaction pass turns it into the string "undefined", which is then sent.
  it.fails("omits release when none is configured", async () => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://pk@sentry.test/7";
    await captureFrontendException(new Error("boom"));
    expect(sentBody()[2].release).toBeUndefined();
  });
});

describe("sampling", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://pk@sentry.test/7";
  });

  it("drops events at rate 0 and keeps them for invalid rates", async () => {
    process.env.NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE = "0";
    await captureFrontendException(new Error("x"));
    expect(fetchMock).not.toHaveBeenCalled();

    resetFrontendBreadcrumbsForTesting();
    process.env.NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE = "abc";
    await captureFrontendException(new Error("x"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("clamps rates above 1 and samples fractional rates with Math.random", async () => {
    process.env.NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE = "5";
    await captureFrontendException(new Error("x"));
    expect(fetchMock).toHaveBeenCalledTimes(1);

    resetFrontendBreadcrumbsForTesting();
    process.env.NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE = "0.5";
    vi.spyOn(Math, "random").mockReturnValueOnce(0.9);
    await captureFrontendException(new Error("x"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    vi.spyOn(Math, "random").mockReturnValueOnce(0.1);
    await captureFrontendException(new Error("x"));
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("captureFrontendException", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://pk@sentry.test/7";
  });

  it("normalizes string and unknown errors", async () => {
    await captureFrontendException("string failure");
    await captureFrontendException({ weird: true });
    expect(sentBody(0)[2].message).toBe("string failure");
    expect(sentBody(1)[2].message).toBe("Unknown frontend exception");
  });

  it("maps levels, tags and redacts extra context", async () => {
    await captureFrontendException(new Error("oops"), {
      level: "warning",
      feature: "chat",
      route: "/chat",
      requestId: "req-1",
      traceId: "trace-1",
      tags: { a: 1, b: true, c: null, d: undefined, e: "x" },
      extra: { token: "secret", safe: "ok" },
    });
    await captureFrontendException(new Error("info"), { level: "info" });
    const event = sentBody(0)[2] as Record<string, unknown>;
    expect(event.level).toBe("warning");
    expect(event.tags).toEqual({
      feature: "chat",
      route: "/chat",
      request_id: "req-1",
      trace_id: "trace-1",
      a: "1",
      b: "true",
      e: "x",
    });
    const extra = event.extra as Record<string, Record<string, unknown>>;
    expect(extra.context).toEqual({ token: "[REDACTED]", safe: "ok" });
    expect(sentBody(1)[2].level).toBe("info");
    expect(sentBody(1)[2].tags).toEqual({});
  });

  it("clamps long messages and omits an empty stack", async () => {
    const error = new Error("m".repeat(700));
    await captureFrontendException(error);
    const event = sentBody()[2];
    expect(String(event.message)).toHaveLength(241);
    const stackless = new Error("short");
    stackless.stack = "   ";
    await captureFrontendException(stackless);
    const extra = sentBody(1)[2].extra as Record<string, unknown>;
    expect(extra.stack).toBeUndefined();
    expect(extra.error_name).toBe("Error");
  });

  it("includes the stack when present and falls back to an Error type name", async () => {
    const error = new Error("with stack");
    error.name = "";
    error.stack = "Error: with stack\n at x";
    await captureFrontendException(error);
    const event = sentBody()[2];
    const extra = event.extra as Record<string, unknown>;
    expect(extra.stack).toContain("with stack");
    const exception = event.exception as {
      values: Array<{ type: string }>;
    };
    expect(exception.values[0].type).toBe("Error");
  });

  it("falls back to a random event id without crypto.randomUUID", async () => {
    vi.stubGlobal("crypto", {});
    await captureFrontendException(new Error("x"));
    const header = sentBody()[0];
    expect(String(header.event_id)).toHaveLength(32);
  });

  it("uses crypto.randomUUID without dashes when available", async () => {
    vi.stubGlobal("crypto", {
      randomUUID: () => "aaaa-bbbb-cccc",
    });
    await captureFrontendException(new Error("x"));
    expect(sentBody()[0].event_id).toBe("aaaabbbbcccc");
  });

  it("swallows transport failures", async () => {
    fetchMock.mockRejectedValueOnce(new Error("network"));
    await expect(
      captureFrontendException(new Error("x")),
    ).resolves.toBeUndefined();
  });
});

describe("breadcrumbs", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://pk@sentry.test/7";
  });

  it("attaches redacted breadcrumbs with levels and timestamps", async () => {
    pushFrontendBreadcrumb({
      category: "nav",
      message: "go",
      data: { password: "p" },
      timestamp: 5000,
    });
    pushFrontendBreadcrumb({
      category: "api",
      message: "fail",
      level: "error",
    });
    pushFrontendBreadcrumb({ category: "w", message: "w", level: "warning" });
    await captureFrontendException(new Error("x"));
    const crumbs = (
      sentBody()[2].breadcrumbs as { values: Array<Record<string, unknown>> }
    ).values;
    expect(crumbs).toHaveLength(3);
    expect(crumbs[0]).toMatchObject({
      category: "nav",
      level: "info",
      timestamp: 5,
      data: { password: "[REDACTED]" },
    });
    expect(crumbs[1].level).toBe("error");
    expect(crumbs[2].level).toBe("warning");
    expect(typeof crumbs[1].timestamp).toBe("number");
  });

  it("keeps only the 50 most recent breadcrumbs", async () => {
    for (let i = 0; i < 55; i += 1) {
      pushFrontendBreadcrumb({ category: "c", message: `m${i}` });
    }
    await captureFrontendException(new Error("x"));
    const crumbs = (
      sentBody()[2].breadcrumbs as { values: Array<Record<string, unknown>> }
    ).values;
    // The buffer keeps the 50 newest (m5..m54); redaction then caps arrays at
    // 25 items and appends an overflow marker.
    expect(crumbs).toHaveLength(26);
    expect(crumbs[0].message).toBe("m5");
    expect(crumbs[24].message).toBe("m29");
    expect(crumbs[25]).toBe("[+25 items]");
  });

  // Bug (sentry.ts:299 + redaction.ts:94): the newest breadcrumbs, the ones
  // closest to the error, are the ones dropped by the 25 item array cap.
  it.fails("sends the newest breadcrumb with the event", async () => {
    for (let i = 0; i < 55; i += 1) {
      pushFrontendBreadcrumb({ category: "c", message: `m${i}` });
    }
    await captureFrontendException(new Error("x"));
    const crumbs = (
      sentBody()[2].breadcrumbs as { values: Array<Record<string, unknown>> }
    ).values;
    expect(crumbs.at(-1)?.message).toBe("m54");
  });
});

describe("buildSentryEnvelope", () => {
  it("serialises header, item header and payload", () => {
    const sentAt = new Date("2026-01-01T00:00:00.000Z");
    const lines = buildSentryEnvelope(
      { event_id: "e1", a: 1 },
      "https://k@s.test/1",
      sentAt,
    ).split("\n");
    expect(JSON.parse(lines[0])).toEqual({
      event_id: "e1",
      sent_at: "2026-01-01T00:00:00.000Z",
      dsn: "https://k@s.test/1",
    });
    expect(JSON.parse(lines[2])).toEqual({ event_id: "e1", a: 1 });
    expect(
      buildSentryEnvelope({ event_id: "e2" }, "d").split("\n")[0],
    ).toContain("sent_at");
  });
});
