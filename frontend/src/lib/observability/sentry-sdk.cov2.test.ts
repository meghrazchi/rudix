import { afterEach, describe, expect, it, vi } from "vitest";

import {
  createSdkBackend,
  loadSentrySdkBackend,
  readSentrySdkConfig,
} from "@/lib/observability/sentry-sdk";

const originalDsn = process.env.NEXT_PUBLIC_SENTRY_DSN;
const originalEnv = process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT;

afterEach(() => {
  if (originalDsn === undefined) delete process.env.NEXT_PUBLIC_SENTRY_DSN;
  else process.env.NEXT_PUBLIC_SENTRY_DSN = originalDsn;
  if (originalEnv === undefined)
    delete process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT;
  else process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT = originalEnv;
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("readSentrySdkConfig", () => {
  it("falls back to development when no environment is available", () => {
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://k@sentry.test/1";
    delete process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT;
    vi.stubEnv("NODE_ENV", "");
    expect(readSentrySdkConfig()?.environment).toBe("development");
  });
});

describe("createSdkBackend", () => {
  it("stamps a missing breadcrumb timestamp in seconds", () => {
    const sentry = { addBreadcrumb: vi.fn(), captureException: vi.fn() };
    vi.spyOn(Date, "now").mockReturnValue(5_000);
    createSdkBackend(sentry as never).addBreadcrumb({
      category: "c",
      message: "m",
    });
    expect(sentry.addBreadcrumb).toHaveBeenCalledWith({
      category: "c",
      message: "m",
      level: "info",
      data: undefined,
      timestamp: 5,
    });
    vi.restoreAllMocks();
  });
});

describe("loadSentrySdkBackend", () => {
  it("returns null and imports nothing outside a browser", async () => {
    vi.stubGlobal("window", undefined);
    const importSdk = vi.fn();
    expect(await loadSentrySdkBackend(importSdk)).toBeNull();
    expect(importSdk).not.toHaveBeenCalled();
  });
});
